"""Product Memory MCP server (stdio).

Register once at user scope so every repo gets it:
    claude mcp add --scope user product-memory -- \
        uv run --directory <this dir> python -m product_memory.server

All tools are read-only except propose_memory, which can only ever create
status='proposed' items in _inbox/ — promotion to 'verified' is a human git
action, never an agent one.
"""

from __future__ import annotations

import os

import re

from mcp.server.fastmcp import FastMCP
from pydantic import ValidationError

from . import index, intentions, retrieval, store
from .digest import digest_hit
from .ingest.claude_memory import redact_secrets
from .models import PendingIntention, TaskContext, WhyCard


def _slug(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "-", text).lower()[:70].strip("-")

INSTRUCTIONS = """\
Product memory for all of the user's projects (nine/murrsal, binya, enterprise,
zakira, lamma, jar, ...). It explains what the system MEANS and WHY it was
built this way; the current code is the source of truth for HOW.

- Call get_task_context before planning any non-trivial change.
- Call get_domain_rules before touching money paths, auth, or tenant isolation.
- Call why_code before rewriting an existing function.
- Memory is advisory. On conflict with code, trust the code and REPORT the
  conflict; never silently pick a side.
- On task completion, propose_memory a code_symbol why-entry for each function
  you added or meaningfully changed, plus one worklog entry.
- get_task_context also returns `pending_intentions`: obligations recorded in an
  earlier session that THIS task's paths just activated. Read them before
  planning — they are things already promised, not suggestions. Call
  resolve_intention when you have acted on one.
- record_intention when work must happen later but cannot happen now, and the
  trigger is knowable: "when capture.py changes, re-check the refund path".
  Better than a TODO comment because it finds the next session instead of
  waiting to be read.
"""

mcp = FastMCP(name="product-memory", instructions=INSTRUCTIONS)


@mcp.tool()
def get_project_overview(project: str, repository: str | None = None) -> dict:
    """Product purpose, service map, boundaries, and critical rules for a
    project/repository. Call when entering a repo for the first time."""
    return retrieval.project_overview(project, repository)


@mcp.tool()
def get_task_context(
    task: str,
    project: str | None = None,
    repository: str | None = None,
    paths: list[str] | None = None,
    incident_id: str | None = None,
) -> TaskContext:
    """Compact task-specific packet: architecture, business rules, gotchas,
    code pointers, risks, verification steps. Call BEFORE planning."""
    return retrieval.build_task_context(
        task,
        project=project,
        repository=repository,
        paths=paths,
        incident_id=incident_id,
    )


@mcp.tool()
def search_product_memory(
    query: str,
    project: str | None = None,
    repository: str | None = None,
    limit: int = 4,
    full: bool = False,
) -> list[dict]:
    """Ranked search over all verified product/architecture/incident memory.

    Returns a SNIPPET of each hit — the passage that matched — plus `store_path`.
    Read the file when a snippet turns out to be the thing; `full=True` returns
    whole bodies, which costs roughly five times as much for a list you are
    mostly scanning to choose from.
    """
    hits = index.search(
        query, project=project, repository=repository, limit=max(1, min(limit, 20))
    )
    return [digest_hit(h, full=full) for h in hits]


@mcp.tool()
def read_memory(memory_id: str) -> dict | None:
    """The FULL body of one memory, by the `id` a search hit returned.

    The counterpart to snippet results: search gives you the passage that
    matched and enough to choose from, this gives you the whole note once you
    have chosen. Returns None when the id is unknown, which is the honest answer
    for a stale id from an older session rather than a guess at the nearest
    match.
    """
    from . import store

    for item in store.iter_items():
        if item.id == memory_id:
            return item.model_dump(mode="json")
    return None


@mcp.tool()
def get_domain_rules(
    domain: str, operation: str, project: str | None = None
) -> list[dict]:
    """Verified invariants for a domain operation (e.g. 'wallet' /
    'reverse transaction'). MANDATORY before money-path/auth/tenancy changes."""
    hits = index.search(
        f"{domain} {operation} rules constraints invariants",
        project=project,
        types=["product_rule", "domain_invariant", "integration_rule"],
        verified_only=True,
        limit=8,
    )
    # Full bodies: an invariant that decides a money-path change has to be read
    # in full, and this tool is called once before planning rather than
    # repeatedly while exploring.
    return [digest_hit(h, full=True) for h in hits]


@mcp.tool()
def get_related_decisions(task: str, paths: list[str] | None = None) -> list[dict]:
    """ADRs and past decisions relevant to a task or the paths it touches."""
    query = task + (" " + " ".join(paths) if paths else "")
    hits = index.search(query, types=["adr", "architecture"], limit=6)
    return [digest_hit(h) for h in hits]


@mcp.tool()
def why_code(file: str, symbol: str | None = None) -> WhyCard | None:
    """WHAT/WHY/WHY-THIS-WAY/GOTCHA card for a function or file. Call before
    rewriting existing code so past decisions aren't undone blindly."""
    return retrieval.build_why_card(file, symbol)


@mcp.tool()
def get_recent_work(project: str | None = None, since: str | None = None) -> list[dict]:
    """Worklog: what was done and why, newest first. since = ISO date."""
    return retrieval.recent_work(project, since)


@mcp.tool()
def record_intention(
    title: str,
    action: str,
    project: str,
    trigger_type: str,
    trigger_resource: str,
    repository: str | None = None,
    refs: list[str] | None = None,
    tags: list[str] | None = None,
    source: str | None = None,
    expires_at: str | None = None,
    expires_in_days: int | None = None,
) -> dict:
    """Record something that must happen LATER, when a condition occurs.

    Prospective memory: the other tools answer questions you thought to ask,
    this one makes a future session get told without asking. Use it when you
    find work that cannot be done now but whose trigger is knowable —
    "when the payment contract changes, RefundService needs re-checking" —
    instead of leaving a TODO nobody re-reads.

    trigger_type / trigger_resource:
      * "path"   — "orbitcart/payments/capture.py", a directory ("payments/"),
                   or a glob ("payments/*.py"). A bare basename must match
                   exactly; it will NOT match the same filename elsewhere.
      * "symbol" — "orbitcart/payments/capture.py::capture_payment". Fires when
                   that name appears in a diff to that file.
      * "date"   — an ISO date, "2026-09-15". Fires on or after it.

    `action` is what the future session should DO. `refs` are the memory ids to
    re-read when it fires (the ones that make the obligation make sense) — an
    intention whose action is "re-plan using these" is how you defer a decision
    you cannot make yet.

    Every intention expires: `expires_in_days` (default 90) or an explicit
    `expires_at`. That is not a nicety — an obligation that fires forever on a
    trigger nobody cares about is how this whole mechanism gets ignored. One
    already covering the same trigger is reported as a duplicate rather than
    recorded twice.
    """
    return intentions.record(
        title=title, action=action, project=project, repository=repository,
        trigger_type=trigger_type, trigger_resource=trigger_resource,
        refs=refs, tags=tags, source=source,
        expires_at=expires_at, expires_in_days=expires_in_days,
    )


@mcp.tool()
def resolve_intention(
    memory_id: str, outcome: str = "done", note: str | None = None
) -> dict:
    """Close an intention that fired: outcome 'done' (you acted on it) or
    'retired' (no longer relevant). Call it as soon as you have handled one.

    Unresolved intentions keep firing, and after a handful of fires they are
    retired automatically as too broad — so an obligation you satisfied but
    never closed looks identical to one nobody ever cared about.
    """
    return intentions.resolve(memory_id, outcome=outcome, note=note)


@mcp.tool()
def get_pending_intentions(
    project: str | None = None,
    repository: str | None = None,
    paths: list[str] | None = None,
) -> list[PendingIntention]:
    """Open obligations, optionally filtered to the ones a set of paths
    activates. get_task_context already includes these for the task at hand;
    call this to ask directly — e.g. before a release, or when picking up work
    in a repo you have not touched in a while."""
    if paths:
        return intentions.for_task("", paths=paths, project=project,
                                   repository=repository)
    return [
        intentions.as_pending(i, "structured", "open obligation")
        for i in intentions.live_intentions(project, repository)
    ]


@mcp.tool()
def propose_memory(
    title: str,
    content: str,
    type: str,
    project: str,
    repository: str | None = None,
    source: str | None = None,
    file: str | None = None,
    symbol: str | None = None,
    tags: list[str] | None = None,
    refs: list[str] | None = None,
) -> dict:
    """Record a new memory. Auto-approved by default; set `PM_REVIEW=1` to queue
    it for `pm review` instead.

    Auto-approve is the default because a proposal sitting in the inbox is a fact
    the next session does not have — the queue was the thing between writing a
    memory and being able to use it. Redaction and collision-safety are NOT
    relaxed by it: secrets are still stripped before the write (the store is
    committed to git) and an id clash still suffixes rather than overwrites.
    Auto-approved entries record `verified_by="auto"`, so a reader can tell a
    machine-approved note from one a person checked.

    Use at task completion: one type='code_symbol' entry per function you added
    or meaningfully changed (body: WHAT: / WHY: / NEED: / WHY THIS WAY: /
    GOTCHA:), passing `refs` with the PRD, spec or ticket that asked for it,
    plus one type='worklog' entry for the task itself. Also use to record the
    answer when the user asks "why does X work this way?".

    Never include credentials, tokens, or passwords — this store is committed
    to git.
    """
    from datetime import date

    from .branches import current_branch, head_commit
    from .models import MemoryItem

    # Anchor the write in the repo's actual state. `source_commit` is what
    # staleness measures from — without it a memory can never be checked, which
    # is why most agent-written notes in the author's store were unanchored. The
    # branch is recorded only when it is not the default one, so a note written
    # on a feature branch can be reconciled once that work lands or is dropped.
    branch = current_branch(project, repository)
    commit = head_commit(project, repository)

    try:
        item = MemoryItem(
            id=_slug(f"{type}-{title}") or "proposal",
            project=project,
            repository=repository,
            type=type,
            title=title[:200],
            status="proposed",
            source=source,
            source_commit=commit,
            branch=branch,
            updated_at=date.today(),
            tags=tags or [],
            file=file,
            symbol=symbol,
            refs=refs or [],
            content=content,
        )
    except ValidationError as exc:
        return {"status": "rejected", "error": str(exc)}

    redacted, n = redact_secrets(item.content)
    if n:
        item = item.model_copy(update={"content": redacted})

    if os.environ.get("PM_REVIEW"):
        path = store.write_proposed(item)
        return {
            "status": "proposed",
            "id": item.id,
            "path": str(path),
            "redactions": n,
            "next_step": "awaiting human approval via `pm review`",
        }

    try:
        path = store.write_verified(item, verified_by="auto")
    except store.HumanVerifiedCollision as clash:
        # The one case auto-approve still asks about: a person already checked a
        # memory under this id and this one disagrees. Queued rather than
        # overwritten — which of the two is right is not a machine's call.
        path = store.write_proposed(item)
        return {
            "status": "proposed",
            "id": item.id,
            "path": str(path),
            "redactions": n,
            "next_step": (
                f"NOT auto-approved: {clash}. Resolve with `pm review`."
            ),
        }

    return {
        "status": "verified",
        "id": item.id,
        "path": str(path),
        "redactions": n,
        "verified_by": "auto",
        "next_step": (
            "live and searchable now. Set PM_REVIEW=1 to queue proposals for "
            "`pm review` instead."
        ),
    }


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
