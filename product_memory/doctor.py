"""`pm doctor` — the checks that would have caught the failures this store has
actually had.

Every check here exists because of something that went wrong silently, not
because it seemed prudent:

  * `pm index` refused to rebuild for weeks and nothing said so. Writes never
    touch the index, so each individual propose_memory looked fine while every
    retrieval served a stale index. -> index_health, duplicate_ids
  * The largest project in the store had no `projects.yaml` entry, so staleness
    could not check it and `pm fire` never scanned it. -> registry_coverage
  * Registry paths went on pointing at repositories that had moved.
    -> registry_paths
  * A sixth of the anchored memories described files that no longer exist, and
    kept being retrieved as authoritative. -> dead_anchors
  * Half the store sits at status 'proposed', while `get_domain_rules` — the
    tool the instructions make mandatory before touching money paths and auth —
    filters to verified only. The guard looked like it was working.
    -> domain_rule_visibility

The point is not the individual checks. It is that a memory store fails QUIETLY:
nothing errors, answers just get worse. So this returns a non-zero exit code and
is meant to run from a hook or cron, where somebody will see it.
"""

from __future__ import annotations

import collections
import sqlite3
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

import yaml

from . import index
from .config import DB_PATH, PROJECTS_FILE, STORE_DIR, load_registry, repo_path
from .models import MemoryItem
from .store import iter_items

# An error breaks a promise the store makes (it cannot be indexed; it claims a
# secret-free git history; a mandatory guard cannot see its own rules). A warning
# degrades answers without breaking anything. Both are reported; only errors fail
# the run unless --strict.
ERROR, WARN, OK = "error", "warn", "ok"


@dataclass
class Finding:
    check: str
    level: str
    summary: str
    detail: list[str] = field(default_factory=list)
    fix: str | None = None

    @property
    def failed(self) -> bool:
        return self.level in (ERROR, WARN)


def _sample(values, limit: int = 5) -> list[str]:
    values = list(values)
    head = [str(v) for v in values[:limit]]
    if len(values) > limit:
        head.append(f"... and {len(values) - limit} more")
    return head


# ------------------------------------------------------------------- checks


def index_health(items: list[MemoryItem], db_path: Path = DB_PATH) -> list[Finding]:
    """Can the index be rebuilt, and is it current?

    Both halves matter and they fail differently: an unbuildable index keeps
    serving the last good one (so retrieval silently ages), and a stale index
    serves memories that no longer say what they say.
    """
    out: list[Finding] = []
    ids = collections.Counter(i.id for i in items if i.store_path and "_inbox" not in i.store_path)
    dupes = {k: v for k, v in ids.items() if v > 1}
    if dupes:
        out.append(Finding(
            "index", ERROR,
            f"{len(dupes)} duplicate item id(s) — index.build refuses to rebuild, "
            f"so retrieval is serving whatever the last successful build produced",
            _sample(f"{k} x{v}" for k, v in dupes.items()),
            "rename the losing file's `id:` (and filename), or merge the two notes",
        ))

    if not db_path.exists():
        out.append(Finding("index", ERROR, f"no index at {db_path.name}",
                           fix="run `pm index`"))
        return out

    try:
        conn = sqlite3.connect(db_path)
        rows = conn.execute("SELECT count(*) FROM items").fetchone()[0]
        conn.close()
    except sqlite3.Error as exc:
        out.append(Finding("index", ERROR, f"index is unreadable: {exc}",
                           fix="run `pm index`"))
        return out

    on_disk = len([i for i in items if i.store_path and "_inbox" not in i.store_path])
    if rows != on_disk:
        out.append(Finding(
            "index", WARN,
            f"index holds {rows} items but the store has {on_disk} — "
            f"{abs(on_disk - rows)} memory/ies are not being served",
            fix="run `pm index`",
        ))

    db_mtime = db_path.stat().st_mtime
    newer = [p for p in STORE_DIR.rglob("*.md") if p.stat().st_mtime > db_mtime]
    if newer:
        out.append(Finding(
            "index", WARN,
            f"{len(newer)} store file(s) are newer than the index",
            _sample(p.name for p in newer),
            "run `pm index` (the MCP server rebuilds on demand, the CLI does not)",
        ))
    if not out:
        out.append(Finding("index", OK, f"{rows} items indexed and current"))
    return out


def registry_coverage(items: list[MemoryItem]) -> list[Finding]:
    """Projects with memories but no registry entry.

    Not cosmetic: `repo_path` returns None for them, so staleness cannot check
    them, `freshness.repository_commit` comes back empty, and — before this was
    found — `pm fire` never scanned them at all.
    """
    try:
        registry = load_registry()["projects"]
    except (OSError, KeyError, yaml.YAMLError) as exc:
        return [Finding("registry", ERROR, f"cannot read {PROJECTS_FILE.name}: {exc}")]

    counts = collections.Counter(i.project for i in items)
    missing = {p: n for p, n in counts.items() if p not in registry}
    if not missing:
        return [Finding("registry", OK, f"all {len(counts)} store project(s) registered")]
    total = sum(missing.values())
    share = total / max(len(items), 1) * 100
    return [Finding(
        "registry", WARN,
        f"{len(missing)} project(s) with {total} memories ({share:.0f}% of the "
        f"store) have no projects.yaml entry — staleness cannot check them and "
        f"`pm fire` cannot resolve their checkout",
        [f"{p}: {n} memories" for p, n in sorted(missing.items(), key=lambda kv: -kv[1])],
        "add them to projects.yaml with a `path:`, or accept that those memories "
        "are never staleness-checked",
    )]


def registry_paths() -> list[Finding]:
    """Registry entries pointing at checkouts that are not there any more."""
    try:
        registry = load_registry()["projects"]
    except (OSError, KeyError, yaml.YAMLError):
        return []  # already reported by registry_coverage
    broken = []
    for project, cfg in registry.items():
        for repo, rcfg in (cfg.get("repositories") or {}).items():
            raw = (rcfg or {}).get("path")
            if not raw:
                broken.append(f"{project}/{repo}: no `path:` set")
                continue
            if not Path(raw).expanduser().exists():
                broken.append(f"{project}/{repo} -> {raw}")
    if not broken:
        return [Finding("registry-paths", OK, "every registry path resolves")]
    return [Finding(
        "registry-paths", WARN,
        f"{len(broken)} registry path(s) do not exist on disk — staleness, "
        f"`why_code` freshness and `pm fire` all go quiet for these",
        broken,
        "fix the `path:` in projects.yaml (a moved checkout looks exactly like a "
        "clean bill of health)",
    )]


def _anchor_exists(root: Path, file: str) -> bool:
    """Does this memory's `file:` resolve inside the checkout?

    Two conventions live in real stores and both are legitimate: a path relative
    to the repo root, and one that repeats the repo name as its first segment
    (`orbitcart/payments/capture.py` under a checkout that IS orbitcart). Checking
    only the first form reported every anchor in this project's own demo store as
    dead — a check that cries wolf on a healthy store is worse than no check,
    because the reader stops reading the run.

    Deliberately not a basename search: a file that moved elsewhere in the tree
    is exactly the case worth reporting, so tolerance stops at the repo prefix.
    """
    if (root / file).exists():
        return True
    parts = Path(file).parts
    return len(parts) > 1 and (root / Path(*parts[1:])).exists()


def dead_anchors(items: list[MemoryItem]) -> list[Finding]:
    """code_symbol memories whose file no longer exists in the checkout.

    These are the most dangerous notes in the store: they retrieve, they read as
    authoritative, and they describe code that is gone.
    """
    gone, checkable = [], 0
    for item in items:
        if not item.file:
            continue
        root = repo_path(item.project, item.repository or "")
        if root is None or not root.exists():
            continue  # registry_* already covers this
        checkable += 1
        if not _anchor_exists(root, item.file):
            gone.append(f"{item.id} -> {item.file}")
    if not checkable:
        return [Finding("anchors", WARN,
                        "no anchored memory could be checked — no resolvable checkouts")]
    if not gone:
        return [Finding("anchors", OK, f"all {checkable} anchored file(s) still exist")]
    return [Finding(
        "anchors", WARN,
        f"{len(gone)} of {checkable} anchored memories point at a file that no "
        f"longer exists ({len(gone)/checkable*100:.0f}%)",
        _sample(gone),
        "mark them `status: outdated` (kept for history, excluded from answers) "
        "or repoint `file:` if the code moved",
    )]


def domain_rule_visibility(items: list[MemoryItem]) -> list[Finding]:
    """Rules that `get_domain_rules` cannot see.

    That tool passes verified_only=True, and the shipped instructions make it
    MANDATORY before money paths, auth and tenant isolation. An unverified
    invariant is therefore not a lower-confidence answer — it is silence, on the
    highest-stakes question the store gets asked.
    """
    kinds = ("product_rule", "domain_invariant", "integration_rule")
    rules = [i for i in items if i.type in kinds]
    if not rules:
        return [Finding("domain-rules", OK, "no rule-type memories in the store")]
    invisible = [i for i in rules if i.status != "verified"]
    if not invisible:
        return [Finding("domain-rules", OK,
                        f"all {len(rules)} rule memories are verified and visible")]
    return [Finding(
        "domain-rules", ERROR,
        f"{len(invisible)} of {len(rules)} rule/invariant memories are not "
        f"'verified', so get_domain_rules cannot return them — the guard the "
        f"instructions call mandatory is answering from "
        f"{(len(rules)-len(invisible))/len(rules)*100:.0f}% of what you know",
        _sample(f"{i.status:8} {i.id}" for i in invisible),
        "promote them with `pm review`, or drop verified_only from that tool and "
        "rank by trust instead of filtering by it",
    )]


def review_backlog(items: list[MemoryItem]) -> list[Finding]:
    """How much of the store nobody has checked."""
    by_status = collections.Counter(i.status for i in items)
    proposed = by_status.get("proposed", 0)
    if not proposed:
        return [Finding("review", OK, "nothing awaiting review")]
    share = proposed / max(len(items), 1) * 100
    level = WARN if share > 25 else OK
    return [Finding(
        "review", level,
        f"{proposed} memories ({share:.0f}%) are 'proposed' — they answer "
        f"searches but carry no verified boost and are invisible to "
        f"verified-only tools",
        [f"{k}: {v}" for k, v in by_status.most_common()],
        "`pm review` walks them one at a time; at this depth consider whether "
        "the two-tier model is earning its keep",
    )]


def intention_health(items: list[MemoryItem], today: date | None = None) -> list[Finding]:
    """Obligations that cannot fire, or that fire and are ignored."""
    from . import intentions as pm_intentions

    today = today or date.today()
    obligations = [i for i in items if i.type == "intention"]
    if not obligations:
        return [Finding("intentions", OK,
                        "no intentions recorded — nothing to check "
                        "(record_intention creates them)")]
    out = []
    live = [i for i in obligations if pm_intentions.is_live(i, today)]
    unreachable = [
        i for i in live
        if repo_path(i.project, i.repository or "") is None
        and i.trigger_type != "date"
    ]
    if unreachable:
        out.append(Finding(
            "intentions", WARN,
            f"{len(unreachable)} live intention(s) name a repository `pm fire` "
            f"cannot resolve, so a commit can never activate them",
            _sample(f"{i.id} ({i.project}/{i.repository})" for i in unreachable),
            "add the repo to projects.yaml",
        ))
    nagging = [i for i in live if i.fired_count >= pm_intentions.FIRE_LIMIT - 1]
    if nagging:
        out.append(Finding(
            "intentions", WARN,
            f"{len(nagging)} intention(s) are one fire from auto-retirement",
            _sample(f"{i.id} (fired {i.fired_count}x)" for i in nagging),
            "resolve them, or accept the trigger was too broad",
        ))
    expiring = [i for i in live if i.expires_at and (i.expires_at - today).days <= 7]
    if expiring:
        out.append(Finding(
            "intentions", OK,
            f"{len(expiring)} intention(s) expire within a week",
            _sample(f"{i.id} (expires {i.expires_at})" for i in expiring),
        ))
    if not out:
        out.append(Finding("intentions", OK,
                           f"{len(live)} live of {len(obligations)} recorded"))
    return out


def branch_scoped(items: list[MemoryItem]) -> list[Finding]:
    """Memories still scoped to a feature branch, and whether it landed.

    A note written on a branch describes code that is not on the default branch
    yet, and reads exactly as authoritative as one that is. Reported here rather
    than resolved, because doctor is read-only — `pm reconcile` acts.
    """
    from . import branches

    scoped = [i for i in items if i.branch]
    if not scoped:
        return [Finding("branches", OK, "no branch-scoped memories")]

    verdicts = collections.Counter()
    detail: dict[str, list[str]] = collections.defaultdict(list)
    for item in scoped:
        status = branches.classify(item)
        verdicts[status.verdict] += 1
        detail[status.verdict].append(f"{item.id} [{status.branch}] — {status.reason}")

    out = []
    actionable = verdicts[branches.MERGED] + verdicts[branches.ABANDONED]
    if actionable:
        out.append(Finding(
            "branches", WARN,
            f"{verdicts[branches.MERGED]} merged and "
            f"{verdicts[branches.ABANDONED]} abandoned branch-scoped memory/ies "
            f"are unreconciled — the merged ones are being penalised in ranking "
            f"though they are now true, and the abandoned ones still answer "
            f"questions about code that will never exist",
            _sample(detail[branches.MERGED] + detail[branches.ABANDONED]),
            "run `pm reconcile` (promotes the merged, marks the abandoned "
            "outdated — nothing is deleted)",
        ))
    if verdicts[branches.OPEN]:
        out.append(Finding("branches", OK,
                           f"{verdicts[branches.OPEN]} memory/ies scoped to a "
                           f"branch still in flight",
                           _sample(detail[branches.OPEN], 3)))
    if verdicts[branches.UNKNOWN]:
        out.append(Finding(
            "branches", WARN,
            f"{verdicts[branches.UNKNOWN]} branch-scoped memory/ies cannot be "
            f"classified",
            _sample(detail[branches.UNKNOWN]),
            "usually a missing checkout (see the registry checks) or a memory "
            "written without a source_commit",
        ))
    return out


def secret_scan(items: list[MemoryItem]) -> list[Finding]:
    """Credential shapes that made it into a git-committed store.

    Redaction runs at write time, so anything here predates it or arrived by
    another path (a hand-written note, an importer).
    """
    from .ingest.claude_memory import redact_secrets

    hits = []
    for item in items:
        _, n = redact_secrets(item.content)
        if n:
            hits.append(f"{item.id} ({n} value(s))")
    if not hits:
        return [Finding("secrets", OK, "no credential shapes found in the store")]
    return [Finding(
        "secrets", ERROR,
        f"{len(hits)} memory/ies contain something shaped like a credential, in "
        f"a store that is committed to git",
        _sample(hits),
        "edit them out and rotate anything real; `redact_secrets` only guards "
        "the write path, not what is already there",
    )]


CHECKS = (
    ("index", lambda items: index_health(items)),
    ("registry", registry_coverage),
    ("registry-paths", lambda items: registry_paths()),
    ("anchors", dead_anchors),
    ("domain-rules", domain_rule_visibility),
    ("review", review_backlog),
    ("intentions", intention_health),
    ("branches", branch_scoped),
    ("secrets", secret_scan),
)


def run(project: str | None = None, store_dir: Path = STORE_DIR) -> list[Finding]:
    """Every check, against the real store. Read-only."""
    items = [
        i for i in iter_items(store_dir, include_inbox=True)
        if not project or i.project == project
    ]
    findings: list[Finding] = []
    for name, check in CHECKS:
        try:
            findings.extend(check(items))
        except Exception as exc:  # a broken check must not hide the others
            findings.append(Finding(name, ERROR, f"check itself failed: {exc!r}"))
    return findings
