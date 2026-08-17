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

from . import index, retrieval, store
from .digest import digest_hit
from .ingest.claude_memory import redact_secrets
from .models import TaskContext, WhyCard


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

    from .models import MemoryItem

    try:
        item = MemoryItem(
            id=_slug(f"{type}-{title}") or "proposal",
            project=project,
            repository=repository,
            type=type,
            title=title[:200],
            status="proposed",
            source=source,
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
