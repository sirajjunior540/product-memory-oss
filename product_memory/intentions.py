"""Prospective memory: obligations that fire when the world moves.

Every other memory type answers a question an agent thought to ask. An
intention answers one nobody asked: *you are touching `capture.py`, and three
sessions ago you promised to revisit `refund.py` when that happened.*

That difference is the whole design. Facts are RETRIEVED — pull, on demand,
ranked by relevance. Intentions are ACTIVATED — matched against something that
just happened, whether or not anyone went looking.

There is no daemon here, deliberately. The store is markdown in git and
`index.sqlite` is disposable, which is what makes the whole thing reviewable in
a pull request; a trigger daemon would buy push semantics by giving that up. So
activation borrows the moments an agent already crosses instead of inventing a
runtime to watch for them:

  1. `get_task_context(task, paths=...)` — every project's CLAUDE.md already
     instructs agents to call this before planning, and it carries the paths the
     task is about. That is an event announcement in all but name, and it costs
     nothing new to listen to. Read-only (see `for_task`).
  2. `pm fire --since <ref>` — git as the event source. `staleness.py` already
     asks git "did this file change after the memory was written"; activation
     asks the same question with the opposite verb: did the world move INTO an
     obligation. This is the path that counts fires.
  3. `resolve_intention` at task completion — the agent that satisfied an
     obligation is the only thing that knows it is done.

Matching is STRUCTURED first: exact path, directory prefix, glob, symbol seen in
the diff. Matching against the task description is a deliberate second tier,
reported as `tier="text"`, because the failure mode that kills a feature like
this is not a missed fire — it is a false one. An intention that fires on every
unrelated commit trains its reader to skip the block, and then prospective
memory is worse than absent. Hence the two guards that are not optional:
mandatory expiry, and auto-retirement of anything that fires FIRE_LIMIT times
without anyone acting on it.
"""

from __future__ import annotations

import fnmatch
import os
import re
import subprocess
from collections.abc import Iterable, Sequence
from datetime import date, timedelta
from pathlib import Path

from . import store
from .config import STORE_DIR, repo_path
from .models import MemoryItem, PendingIntention

# An obligation with no end date is a false-fire generator with no off switch,
# so `record` always sets one. 90 days is long enough to outlive the work that
# prompted it and short enough that a forgotten intention dies on its own.
DEFAULT_TTL_DAYS = 90
# A date trigger stops nagging a month after its due date; by then it either
# happened or it is not going to.
DATE_TTL_DAYS = 30
# Fired this many times through `pm fire` without anyone resolving it means the
# trigger is wrong, not that the reader is lazy. Retire it and say so.
FIRE_LIMIT = 5

LIVE_STATES = ("pending", "fired")
TRIGGER_TYPES = ("path", "symbol", "date")

_IDENT_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]{2,}")
_TASK_TOKEN_RE = re.compile(r"[A-Za-z0-9_./]+")


def _slug(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "-", text).lower()[:70].strip("-")


def _norm(path: str) -> str:
    return path.strip().replace("\\", "/").lstrip("./")


# ---------------------------------------------------------------- matching


def _path_hit(resource: str, changed: str) -> bool:
    """Does a changed path satisfy a path trigger?

    Exact match, directory prefix, glob, or a partial path under a repo prefix
    ("payments/capture.py" matching "orbitcart/payments/capture.py").

    What is deliberately NOT a match: a bare basename. A trigger written as
    `capture.py` firing for every `capture.py` in the tree is precisely the
    false fire this function exists to prevent, so a resource with no `/` in it
    has to match exactly.
    """
    resource, changed = _norm(resource), _norm(changed)
    if not resource or not changed:
        return False
    if any(c in resource for c in "*?["):
        return fnmatch.fnmatch(changed, resource) or fnmatch.fnmatch(
            changed, f"*/{resource}"
        )
    if resource.endswith("/"):
        return f"/{changed}".find(f"/{resource}") >= 0
    if resource == changed:
        return True
    return "/" in resource and changed.endswith(f"/{resource}")


def split_symbol(resource: str) -> tuple[str, str]:
    """`"payments/capture.py::capture_payment"` -> (path, symbol)."""
    path_part, sep, symbol = resource.rpartition("::")
    if not sep:
        return "", resource.strip()
    return path_part.strip(), symbol.strip()


def _symbol_hit(
    resource: str, paths: Sequence[str], symbols: set[str] | None
) -> tuple[str, bool] | None:
    """Reason for a symbol trigger firing, plus whether it was a full match.

    `symbols=None` means "the event does not know which symbols changed" (the
    `get_task_context` path, which sees paths only). A symbol trigger then
    degrades to its path part and says so, rather than silently not firing —
    the alternative is an obligation that only ever activates from git.
    `symbols=set()` means "known, and none of them" and does not fire.
    """
    path_part, symbol = split_symbol(resource)
    if not symbol:
        return None
    if path_part and not any(_path_hit(path_part, p) for p in paths):
        return None
    if symbols is None:
        if not path_part:
            return None
        return (f"{path_part} is in scope; symbol {symbol} not verified "
                f"(no diff to check)", False)
    if symbol in symbols:
        return (f"{symbol} appears in the diff", True)
    return None


def _task_mentions(resource: str, task: str) -> str | None:
    """Second-tier match: the task text names the trigger's file or symbol.

    Kept strict on purpose — whole tokens only, and nothing shorter than four
    characters — because this tier has no event behind it and every false fire
    it produces is spent from the reader's willingness to look at the block.
    """
    if not task:
        return None
    tokens = {t.lower().strip(".") for t in _TASK_TOKEN_RE.findall(task)}
    path_part, symbol = split_symbol(resource)
    candidates = []
    for value in (symbol, Path(_norm(path_part or resource)).name):
        if value and len(value) > 3:
            candidates.append(value)
    for value in candidates:
        if value.lower() in tokens:
            return f"task description mentions {value}"
    return None


def _match(
    item: MemoryItem,
    *,
    paths: Sequence[str],
    symbols: set[str] | None,
    task: str,
    today: date,
) -> tuple[str, str] | None:
    """(tier, reason) if this intention fires for this event, else None."""
    resource = item.trigger_resource or ""
    if item.trigger_type == "date":
        try:
            due = date.fromisoformat(resource)
        except ValueError:
            return None
        if today >= due:
            overdue = (today - due).days
            return ("structured", f"due {resource}"
                    + (f", {overdue} day(s) ago" if overdue else " today"))
        return None

    if item.trigger_type == "path":
        for changed in paths:
            if _path_hit(resource, changed):
                return ("structured", f"changed path {changed} matches {resource}")
    elif item.trigger_type == "symbol":
        hit = _symbol_hit(resource, paths, symbols)
        if hit:
            return ("structured", hit[0])

    mention = _task_mentions(resource, task)
    if mention:
        return ("text", mention)
    return None


def as_pending(item: MemoryItem, tier: str, reason: str) -> PendingIntention:
    return PendingIntention(
        id=item.id,
        intention=item.title,
        action=item.content,
        trigger=f"{item.trigger_type}: {item.trigger_resource}",
        reason=reason,
        tier=tier,  # type: ignore[arg-type]
        context_refs=item.refs,
        state=item.state or "pending",
        fired_count=item.fired_count,
        expires_at=item.expires_at,
        store_path=item.store_path,
    )


def is_live(item: MemoryItem, today: date | None = None) -> bool:
    """Open, unexpired, and actually an intention."""
    today = today or date.today()
    return (
        item.type == "intention"
        and (item.state or "pending") in LIVE_STATES
        and not (item.expires_at and item.expires_at < today)
        # An obligation from a branch that was dropped describes work that will
        # never be needed. `pm reconcile` marks those 'outdated'; without this
        # they would keep firing.
        and item.status != "outdated"
    )


def activations(
    items: Iterable[MemoryItem],
    *,
    paths: Sequence[str] = (),
    symbols: set[str] | None = None,
    task: str = "",
    today: date | None = None,
) -> list[PendingIntention]:
    """The pure matcher: which of these intentions this event activates.

    Pure by design — no store, no index, no git — so `eval/activations.json`
    can score it directly on positive AND negative cases. False-fire rate is
    the number that decides whether anyone leaves this feature switched on, and
    it cannot be measured through a layer that needs a git checkout to answer.
    """
    today = today or date.today()
    paths = [p for p in paths if p]
    fired: list[PendingIntention] = []
    for item in items:
        if not is_live(item, today):
            continue
        hit = _match(item, paths=paths, symbols=symbols, task=task, today=today)
        if hit:
            fired.append(as_pending(item, *hit))
    # Structured matches first: they have an event behind them, the text tier
    # only has a word in a sentence.
    fired.sort(key=lambda p: (p.tier != "structured", -p.fired_count, p.id))
    return fired


# ------------------------------------------------------------------- store


def all_intentions(
    project: str | None = None,
    repository: str | None = None,
    store_dir: Path = STORE_DIR,
) -> list[MemoryItem]:
    """Every intention in the store, inbox included — a queued proposal is
    still an obligation someone recorded, and hiding it until review would
    lose exactly the fire it was written for."""
    out = []
    for item in store.iter_items(store_dir, include_inbox=True):
        if item.type != "intention":
            continue
        if project and item.project != project:
            continue
        if repository and item.repository != repository:
            continue
        out.append(item)
    return sorted(out, key=lambda i: i.id)


def live_intentions(
    project: str | None = None,
    repository: str | None = None,
    today: date | None = None,
    store_dir: Path = STORE_DIR,
) -> list[MemoryItem]:
    today = today or date.today()
    return [
        i for i in all_intentions(project, repository, store_dir)
        if is_live(i, today)
    ]


def _find(memory_id: str, store_dir: Path = STORE_DIR) -> MemoryItem | None:
    for item in store.iter_items(store_dir, include_inbox=True):
        if item.id == memory_id:
            return item
    return None


def default_dedupe_key(trigger_type: str, trigger_resource: str, title: str) -> str:
    return f"{trigger_type}:{_norm(trigger_resource)}:{_slug(title)[:40]}"


def record(
    *,
    title: str,
    action: str,
    project: str,
    trigger_type: str,
    trigger_resource: str,
    repository: str | None = None,
    refs: Sequence[str] | None = None,
    tags: Sequence[str] | None = None,
    source: str | None = None,
    expires_at: str | None = None,
    expires_in_days: int | None = None,
    dedupe_key: str | None = None,
    today: date | None = None,
    store_dir: Path = STORE_DIR,
) -> dict:
    """Write a new intention, or report the live one that already covers it.

    Creation follows the same trust default as `propose_memory`: auto-approved
    unless `PM_REVIEW=1`, secrets redacted either way. What it does not allow is
    an unbounded obligation — `expires_at` is always set, whether the caller
    picked it or not.
    """
    from .ingest.claude_memory import redact_secrets

    today = today or date.today()
    if trigger_type not in TRIGGER_TYPES:
        return {"status": "rejected",
                "error": f"trigger_type must be one of {list(TRIGGER_TYPES)}"}
    trigger_resource = (trigger_resource or "").strip()
    if not trigger_resource:
        return {"status": "rejected", "error": "trigger_resource is required"}
    if not (title or "").strip() or not (action or "").strip():
        return {"status": "rejected", "error": "title and action are required"}

    due: date | None = None
    if trigger_type == "date":
        try:
            due = date.fromisoformat(trigger_resource)
        except ValueError:
            return {"status": "rejected",
                    "error": "a date trigger_resource must be ISO YYYY-MM-DD"}
    if trigger_type == "symbol":
        # A bare symbol name would fire on any diff mentioning it anywhere,
        # which is the broad-trigger failure this whole design is built to
        # avoid. Anchor it to a file.
        sym_path, sym_name = split_symbol(trigger_resource)
        if not (sym_path and sym_name):
            return {"status": "rejected",
                    "error": "a symbol trigger needs 'path/to/file.py::symbol_name'"}

    if expires_at:
        try:
            expiry = date.fromisoformat(expires_at)
        except ValueError:
            return {"status": "rejected", "error": "expires_at must be ISO YYYY-MM-DD"}
    elif expires_in_days:
        expiry = today + timedelta(days=max(1, expires_in_days))
    elif due:
        expiry = due + timedelta(days=DATE_TTL_DAYS)
    else:
        expiry = today + timedelta(days=DEFAULT_TTL_DAYS)
    if expiry < today:
        return {"status": "rejected",
                "error": f"expires_at {expiry} is already past"}

    key = dedupe_key or default_dedupe_key(trigger_type, trigger_resource, title)
    for existing in live_intentions(project, today=today, store_dir=store_dir):
        if existing.dedupe_key == key:
            return {
                "status": "duplicate",
                "id": existing.id,
                "path": existing.store_path,
                "next_step": (
                    "an open intention already covers this trigger — resolve or "
                    "let it expire rather than recording a second one"
                ),
            }

    body = f"WHEN: {trigger_type} {trigger_resource} changes\nDO: {action.strip()}"
    if trigger_type == "date":
        body = f"WHEN: {trigger_resource} arrives\nDO: {action.strip()}"
    body, redactions = redact_secrets(body)

    from .branches import current_branch, head_commit

    item = MemoryItem(
        id=f"intention-{_slug(title)}" or "intention",
        project=project,
        repository=repository,
        type="intention",
        title=title[:200],
        status="proposed",
        source=source,
        source_commit=head_commit(project, repository),
        branch=current_branch(project, repository),
        updated_at=today,
        tags=list(tags or []),
        refs=list(refs or []),
        trigger_type=trigger_type,  # type: ignore[arg-type]
        trigger_resource=trigger_resource,
        state="pending",
        expires_at=expiry,
        dedupe_key=key,
        content=body,
    )

    # Inbox derived from store_dir, not the module default: a call scoped to one
    # store must not be able to write into another one.
    inbox_dir = store_dir / "_inbox"
    if os.environ.get("PM_REVIEW"):
        path = store.write_proposed(item, inbox_dir=inbox_dir)
        return {"status": "proposed", "id": item.id, "path": str(path),
                "expires_at": expiry.isoformat(), "redactions": redactions,
                "next_step": "awaiting human approval via `pm review`"}
    try:
        path = store.write_verified(item, verified_by="auto", store_dir=store_dir)
    except store.HumanVerifiedCollision as clash:
        path = store.write_proposed(item, inbox_dir=inbox_dir)
        return {"status": "proposed", "id": item.id, "path": str(path),
                "expires_at": expiry.isoformat(), "redactions": redactions,
                "next_step": f"NOT auto-approved: {clash}. Resolve with `pm review`."}
    return {
        "status": "recorded", "id": item.id, "path": str(path),
        "state": "pending", "expires_at": expiry.isoformat(),
        "redactions": redactions,
        "next_step": (
            "will surface in get_task_context when a task touches this trigger, "
            "and in `pm fire` when a commit does"
        ),
    }


def _rewrite(item: MemoryItem, store_dir: Path = STORE_DIR) -> Path:
    """Persist a lifecycle change in place.

    Uses `write_item`, not `write_verified`: state transitions are the one thing
    an agent is allowed to change about an existing memory. They are cheap,
    reversible, and recorded in git — and the agent that satisfied an obligation
    is the only thing that knows it is closed. The transition does not touch
    `status`, so it cannot launder a proposal into a verified fact.
    """
    if item.store_path:
        path = Path(item.store_path)
        path.write_text(store.serialize_item(item), encoding="utf-8")
        return path
    return store.write_item(item, store_dir)


def resolve(
    memory_id: str,
    outcome: str = "done",
    note: str | None = None,
    today: date | None = None,
    store_dir: Path = STORE_DIR,
) -> dict:
    """Close an intention: `done` (acted on) or `retired` (no longer relevant)."""
    today = today or date.today()
    if outcome not in ("done", "retired"):
        return {"status": "rejected", "error": "outcome must be 'done' or 'retired'"}
    item = _find(memory_id, store_dir)
    if item is None or item.type != "intention":
        return {"status": "unknown",
                "error": f"no intention with id {memory_id!r}",
                "next_step": "list open ones with `pm intentions`"}
    if (item.state or "pending") not in LIVE_STATES:
        return {"status": "already_closed", "id": item.id, "state": item.state}

    line = f"\n\nRESOLVED {today.isoformat()} ({outcome})"
    if note:
        line += f": {note.strip()}"
    updated = item.model_copy(update={
        "state": outcome, "updated_at": today,
        "content": item.content.rstrip() + line,
    })
    path = _rewrite(updated, store_dir)
    return {"status": outcome, "id": item.id, "path": str(path)}


def sweep(today: date | None = None, store_dir: Path = STORE_DIR) -> list[dict]:
    """Retire what should no longer fire: expired, or fired past FIRE_LIMIT.

    This is the guard that keeps the feature usable. A stale intention firing on
    every commit is not a minor annoyance — it is how the reader learns to skip
    the block, which costs the real fires too.
    """
    today = today or date.today()
    retired = []
    for item in all_intentions(store_dir=store_dir):
        if (item.state or "pending") not in LIVE_STATES:
            continue
        reason = None
        if item.expires_at and item.expires_at < today:
            reason = f"expired {item.expires_at.isoformat()}"
        elif item.fired_count >= FIRE_LIMIT:
            reason = (f"fired {item.fired_count}x without being acted on — "
                      f"the trigger is too broad")
        if not reason:
            continue
        updated = item.model_copy(update={
            "state": "retired", "updated_at": today,
            "content": f"{item.content.rstrip()}\n\nRETIRED {today.isoformat()}: {reason}",
        })
        _rewrite(updated, store_dir)
        retired.append({"id": item.id, "reason": reason})
    return retired


# ------------------------------------------------------------- activation


def for_task(
    task: str,
    *,
    paths: Sequence[str] | None = None,
    project: str | None = None,
    repository: str | None = None,
    today: date | None = None,
    store_dir: Path = STORE_DIR,
) -> list[PendingIntention]:
    """The `get_task_context` path. READ-ONLY, on purpose.

    A single session calls `get_task_context` several times, so counting those
    as fires would churn the store in git and burn through FIRE_LIMIT in an
    afternoon. `pm fire` — one commit, one event — is the path that counts.
    This one only reports.
    """
    return activations(
        live_intentions(project, repository, today, store_dir),
        paths=list(paths or []),
        symbols=None,
        task=task,
        today=today,
    )


def changed_in(
    project: str, repository: str, since: str, until: str = "HEAD"
) -> tuple[list[str], set[str]]:
    """(changed paths, identifiers touched) between two refs in a repo.

    The identifier set is what makes a symbol trigger more precise than its
    file: names appearing on changed diff lines, not every name in the file.
    """
    repo = repo_path(project, repository)
    if repo is None or not repo.exists():
        raise FileNotFoundError(f"no checkout for {project}/{repository}")

    def git(*args: str) -> str:
        proc = subprocess.run(
            ["git", "-C", str(repo), *args],
            capture_output=True, text=True, timeout=30,
        )
        if proc.returncode:
            # git's own message, not "exit status 128" — the usual cause is a
            # ref that does not exist in a shallow or young checkout, and the
            # exit code alone sends the reader looking in the wrong place.
            raise ValueError(
                f"git {' '.join(args)}: {proc.stderr.strip() or 'failed'}"
            )
        return proc.stdout

    paths = [p for p in git("diff", "--name-only", f"{since}..{until}").splitlines() if p]
    symbols: set[str] = set()
    diff = git("diff", "-U0", f"{since}..{until}")
    for line in diff.splitlines():
        if line.startswith(("+++", "---")):
            continue
        if line.startswith(("+", "-")) or line.startswith("@@"):
            symbols.update(_IDENT_RE.findall(line))
    return paths, symbols


def fire(
    *,
    since: str = "HEAD~1",
    until: str = "HEAD",
    project: str | None = None,
    repository: str | None = None,
    paths: Sequence[str] | None = None,
    symbols: set[str] | None = None,
    dry_run: bool = False,
    today: date | None = None,
    store_dir: Path = STORE_DIR,
) -> dict:
    """Git-driven activation: what did this range of commits activate?

    Explicit `paths`/`symbols` skip git entirely, which is how the CLI stays
    testable without a fixture repo.
    """
    today = today or date.today()
    result: dict = {"retired": [] if dry_run else sweep(today, store_dir),
                    "fired": [], "errors": []}

    # Scopes come from the INTENTIONS, not from projects.yaml. Scoping activation
    # to the registry meant a project with memories but no registry entry could
    # never fire — in the author's own store that silently covered the single
    # largest project, 17% of the store. An obligation must not be unreachable
    # because of a missing config line; an unresolvable checkout is reported as
    # an error below instead of skipped in silence.
    scopes: list[tuple[str, str | None]] = []
    if paths is not None:
        scopes = [(project or "", repository)]
    else:
        scopes = sorted({
            (i.project, i.repository)
            for i in live_intentions(project, repository, today, store_dir)
        })

    for scope_project, scope_repo in scopes:
        if paths is not None:
            scope_paths, scope_symbols = list(paths), symbols
        else:
            try:
                scope_paths, scope_symbols = changed_in(
                    scope_project, scope_repo or "", since, until
                )
            except (FileNotFoundError, ValueError, subprocess.SubprocessError) as exc:
                result["errors"].append(f"{scope_project}/{scope_repo}: {exc}")
                continue
        if not scope_paths:
            continue
        candidates = live_intentions(
            scope_project or None, scope_repo, today, store_dir
        )
        hits = activations(
            candidates, paths=scope_paths, symbols=scope_symbols, today=today
        )
        by_id = {i.id: i for i in candidates}
        for hit in hits:
            entry = {"id": hit.id, "project": scope_project,
                     "repository": scope_repo, "intention": hit.intention,
                     "reason": hit.reason, "tier": hit.tier}
            if not dry_run:
                item = by_id[hit.id]
                updated = item.model_copy(update={
                    "state": "fired",
                    "fired_count": item.fired_count + 1,
                    "last_fired": today,
                })
                _rewrite(updated, store_dir)
                entry["fired_count"] = updated.fired_count
                if updated.fired_count >= FIRE_LIMIT:
                    result["retired"].extend(sweep(today, store_dir))
            result["fired"].append(entry)
    return result
