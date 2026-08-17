"""Bulk-import a large documentation tree (hundreds to thousands of files).

Dumping every markdown file into the store is the obvious move and the wrong
one: a big docs tree is mostly vendored third-party reference, superseded
copies, and scratch notes. Imported raw, that noise outranks the curated
memories and the store gets worse, not better.

So this importer filters hard and records provenance:

  * VENDORED files are skipped outright — Chrome DevTools issue descriptions
    (`corsOriginMismatch.md`), eslint/tslint rule docs (`prefer-enum-
    initializers.md`), and similar. They describe other people's software.
  * DUPLICATES are collapsed by content hash, keeping the copy in the most
    authoritative classification directory. Archive trees are usually full of
    older copies of files that also exist under current/.
  * CLASSIFICATION drives status: a repo that already sorts docs into
    current/ vs needs-review/ vs archive/ has done the triage for us —
    current/ and needs-review/ land as 'proposed', archive/ as 'outdated'
    (searchable for history, excluded from default retrieval).

Nothing lands as 'verified'. Bulk-imported docs are leads, not truth.
"""

from __future__ import annotations

import hashlib
import re
import subprocess
from pathlib import Path

from ..models import MemoryItem
from ..store import write_item
from .claude_memory import redact_secrets

# Content beyond this is left in the file; the item keeps a pointer. Most docs
# fit; long ones are read from disk by the agent when the pointer is followed.
MAX_CONTENT = 4000
MIN_CONTENT = 120  # below this a doc is a stub with no retrievable signal

# --- vendored / third-party detection -------------------------------------
# Chrome DevTools ships issue descriptions as camelCase filenames; eslint and
# typescript-eslint ship one file per rule as kebab-case verbs.
_VENDORED_NAME_RE = re.compile(
    r"^(?:[a-z]+[A-Z][A-Za-z]*"                      # corsOriginMismatch
    r"|(?:no|prefer|require|consistent)-[a-z-]+"      # prefer-enum-initializers
    r"|ar[A-Z][A-Za-z]*)\.md$"                        # arUntrustworthyReporting…
)
_VENDORED_BODY_RE = re.compile(
    r"(?i)(chrome devtools|this rule (?:is|enforces|disallows)|"
    r"typescript-eslint|eslint-plugin|\bMDN\b|developer\.chrome\.com)"
)
_EXCLUDE_PARTS = {
    "node_modules", "vendor", "worktrees", "site-packages",
    "dist", "build", "__pycache__",
}


def _is_excluded(path: Path, root: Path) -> bool:
    """Skip dependency trees and agent tooling.

    Any dot-directory under the root is skipped: `.claude/`, `.agents/`,
    `.jarvis/`, `.cursor/`, `.venv/`, `.pytest_cache/`. These hold skills,
    prompts, caches and tool state — thousands of files describing the
    tooling rather than the product. One repo here had 2,008 markdown files
    under `.jarvis/` and 4 real ones; another had 202 skill files and ~28
    real docs. Without this rule the tooling drowns the product.
    """
    parts = path.relative_to(root).parts
    if _EXCLUDE_PARTS & set(parts):
        return True
    return any(part.startswith(".") for part in parts[:-1])

# --- type inference from filename + first heading -------------------------
_TYPE_RULES: list[tuple[re.Pattern, str]] = [
    (re.compile(r"(?i)\b(adr|rfc|proposal|epic|brief|plan|roadmap)\b"), "adr"),
    (re.compile(r"(?i)\b(runbook|playbook|setup|install|deploy|guide|how[-_]?to)\b"), "runbook"),
    (re.compile(r"(?i)\b(fix|bug|issue|incident|postmortem|debug|investigation|"
                r"troubleshoot|gotcha|antipattern|mismatch|error)\b"), "gotcha"),
    (re.compile(r"(?i)\b(rule|policy|invariant|constraint|commission|pricing|"
                r"settlement|payout|wallet)\b"), "product_rule"),
    (re.compile(r"(?i)\b(architecture|design|model|schema|contract|api|flow)\b"), "architecture"),
]

_STATUS_BY_CLASSIFICATION = {
    "current": "proposed",
    "needs-review": "proposed",
    "archive": "outdated",
}

# The "✅ Authentication Error Fixed!" genre: session-completion reports left
# behind by past agent runs. They describe a MOMENT, not the system, and they
# are the single biggest source of noise in an agent-era docs tree. They are
# genuinely worklogs, so they are filed as such and marked outdated — kept for
# "what did we do back then", kept out of default retrieval.
# The leading marker group in the first version was inert — `.*` followed it,
# so this reduced to "contains one of these words anywhere" and buried real
# documentation: "Settlement rules summary" and "Wallet Reconciliation:
# Executive Summary" were both filed as outdated worklogs and dropped out of
# default retrieval. The genre is recognisable by SHAPE, not vocabulary:
# a celebratory marker, or a past-tense completion claim at the very end of
# the heading ("Build Fixes Applied", "… — SUCCESS!").
_SESSION_REPORT_RE = re.compile(
    r"""(?ix)
      ^[\s]*[✅🎉🎯🚀✨]                       # opens with a celebration marker
    | \b(?:fixed|applied|completed|done|shipped|working)\s*[!.]*\s*$
                                              # or ends on a completion claim
    | \bimplementation\s+summary\b          # or is explicitly a session report
    | \bsuccess(?:fully)?\s*[!.]*\s*$
    """
)


def _doc_id(project: str, repository: str, rel: Path) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", f"{project}-{repository}-{rel}".lower()).strip("-")
    digest = hashlib.sha256(str(rel).encode()).hexdigest()[:6]
    return f"doc-{base[:88]}-{digest}"


def _is_vendored(path: Path, text: str) -> bool:
    if _VENDORED_NAME_RE.match(path.name):
        return True
    return bool(_VENDORED_BODY_RE.search(text[:800]))


def _classification(path: Path, root: Path) -> str | None:
    """First path segment under the root, when it is a known triage bucket."""
    parts = path.relative_to(root).parts
    return parts[0] if parts and parts[0] in _STATUS_BY_CLASSIFICATION else None


def _infer_type(name: str, heading: str) -> str:
    haystack = f"{name} {heading}"
    for pattern, memory_type in _TYPE_RULES:
        if pattern.search(haystack):
            return memory_type
    return "architecture"


def _heading(text: str, fallback: str) -> str:
    for line in text.splitlines():
        if line.startswith("#"):
            return line.lstrip("# ").strip()[:200]
    return fallback


def _head_commit(repo: Path) -> str | None:
    try:
        return subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "--short", "HEAD"],
            capture_output=True, text=True, timeout=10, check=True,
        ).stdout.strip()
    except subprocess.SubprocessError:
        return None


def run(
    project: str,
    repository: str,
    root: Path,
    repo_root: Path,
    dry_run: bool = True,
) -> dict:
    """Import every eligible markdown file under `root`.

    Returns counts plus the skip reasons, so a dry run tells you exactly what
    a real run would drop and why.
    """
    root, repo_root = Path(root).expanduser(), Path(repo_root).expanduser()
    commit = _head_commit(repo_root)

    stats = {
        "imported": 0, "vendored": 0, "duplicate": 0, "too_short": 0, "session_reports": 0, "redactions": 0,
        "by_status": {}, "by_type": {}, "samples": [],
    }
    seen_hashes: dict[str, str] = {}
    candidates: list[tuple[Path, str, str]] = []

    for path in sorted(root.rglob("*.md")):
        if _is_excluded(path, root):
            continue
        text = path.read_text(encoding="utf-8", errors="replace").strip()
        if len(text) < MIN_CONTENT:
            stats["too_short"] += 1
            continue
        if _is_vendored(path, text):
            stats["vendored"] += 1
            continue
        classification = _classification(path, root) or "current"
        candidates.append((path, text, classification))

    # Prefer current/ over needs-review/ over archive/ when content repeats.
    priority = {"current": 0, "needs-review": 1, "archive": 2}
    candidates.sort(key=lambda c: priority.get(c[2], 3))

    for path, text, classification in candidates:
        digest = hashlib.sha256(text.encode()).hexdigest()[:16]
        if digest in seen_hashes:
            stats["duplicate"] += 1
            continue
        seen_hashes[digest] = str(path)

        rel = path.relative_to(repo_root)
        heading = _heading(text, path.stem.replace("_", " "))
        status = _STATUS_BY_CLASSIFICATION.get(classification, "proposed")
        if _SESSION_REPORT_RE.search(heading) or _SESSION_REPORT_RE.search(path.stem):
            memory_type, status = "worklog", "outdated"
            stats["session_reports"] += 1
        else:
            memory_type = _infer_type(path.name, heading)
        body = text[:MAX_CONTENT]
        if len(text) > MAX_CONTENT:
            body += f"\n\n[truncated — full document: {rel}]"
        # Repo docs carry live credentials too — a docs site mirroring old
        # ops notes reintroduced prod passwords that were already redacted
        # once on the auto-memory path. Redact on EVERY write into the store.
        body, redactions = redact_secrets(body)
        stats["redactions"] += redactions

        item = MemoryItem(
            # project+repo scope prevents cross-repo collisions; the digest
            # suffix prevents two long paths colliding once truncated to 90.
            id=_doc_id(project, repository, rel),
            project=project,
            repository=repository,
            type=memory_type,
            title=heading,
            status=status,
            source=str(rel),
            source_commit=commit,
            tags=[t for t in re.split(r"[^a-z0-9]+", path.stem.lower()) if len(t) > 3][:8],
            content=body,
        )
        if not dry_run:
            write_item(item)
        stats["imported"] += 1
        stats["by_status"][status] = stats["by_status"].get(status, 0) + 1
        stats["by_type"][memory_type] = stats["by_type"].get(memory_type, 0) + 1
        if len(stats["samples"]) < 8:
            stats["samples"].append(f"[{memory_type}/{status}] {heading[:70]}")

    return stats
