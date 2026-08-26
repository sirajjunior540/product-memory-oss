"""Data contracts for the Product Memory store.

These models ARE the design: every layer (store, index, retrieval, MCP tools)
speaks in these types. Markdown files in memory-store/ deserialize into
MemoryItem; MCP tools return TaskContext / ContextPacket structures.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Literal

from pydantic import BaseModel, Field

MemoryType = Literal[
    "architecture",
    "product_rule",
    "domain_invariant",
    "integration_rule",
    "adr",
    "incident",
    "gotcha",
    "runbook",
    "code_symbol",
    "worklog",
    "risk",
    "verification",
    # Prospective memory: an obligation that fires when the world moves,
    # rather than a fact that answers a question. See intentions.py.
    "intention",
]

MemoryStatus = Literal["verified", "proposed", "outdated"]

# `status` is TRUST (did a human check this?); `state` is LIFECYCLE (is this
# obligation still open?). They are deliberately separate fields: an intention
# a person verified is still allowed to be done, and an unreviewed one is still
# allowed to be pending. Only intentions carry a state.
IntentionState = Literal["pending", "fired", "done", "retired"]
TriggerType = Literal["path", "symbol", "date"]


class MemoryItem(BaseModel):
    """One fact — one markdown file under memory-store/.

    Frontmatter maps to these fields; the markdown body is `content`.
    """

    id: str
    project: str
    repository: str | None = None
    service: str | None = None
    type: MemoryType
    title: str
    status: MemoryStatus = "proposed"
    source: str | None = None  # doc path, "PR #1234", incident id, session note
    source_commit: str | None = None
    # Where the NEED came from: PRD/spec paths, ticket ids, issue URLs. A
    # docstring says what a function does; these say why it was asked for at
    # all — the part that is otherwise lost once the ticket is closed.
    refs: list[str] = Field(default_factory=list)
    verified_by: str | None = None
    updated_at: date | None = None
    # The branch this was written on, when it was not the repo's default.
    #
    # Metadata, deliberately NOT part of the id. Keying by branch would turn the
    # same fact written on two branches into two live, rival notes under
    # different ids — which is the duplicate-id collision this store already had
    # to fix once, except by design. It also breaks updates: write_verified
    # overwrites by id, so a branch in the id means an update from another branch
    # creates a rival instead of revising the original.
    #
    # Its presence means "not yet reconciled onto the default branch": a memory
    # written on a feature branch describes code that does not exist on main yet,
    # which reads exactly as authoritative as one that does. That is the mirror
    # of staleness — wrong about the present rather than the past — so it takes a
    # rank penalty until `pm reconcile` resolves it, and is never hidden.
    branch: str | None = None
    tags: list[str] = Field(default_factory=list)
    # code_symbol items only:
    file: str | None = None
    symbol: str | None = None
    # intention items only (prospective memory — see intentions.py). Trigger
    # matching is structured, so these are real fields rather than prose in the
    # body: `refs` carries the memory ids to re-read when the intention fires.
    trigger_type: TriggerType | None = None
    trigger_resource: str | None = None  # path, "path::symbol", or ISO date
    state: IntentionState | None = None
    # Never optional in practice: `intentions.record` always sets one. An
    # obligation with no end date is a false-fire generator with no off switch.
    expires_at: date | None = None
    fired_count: int = 0
    last_fired: date | None = None
    dedupe_key: str | None = None
    # body + provenance of the store file itself:
    content: str = ""
    store_path: str | None = None


class PendingIntention(BaseModel):
    """An obligation that just fired, as returned inside context packets.

    `reason` is the whole point: an intention arriving without the event that
    activated it reads as unexplained nagging, and gets ignored.
    """

    id: str
    intention: str  # the title: what has to happen
    action: str  # the body: WHEN/DO, and any why
    trigger: str  # human-readable trigger, e.g. "path: payments/capture.py"
    reason: str  # what activated it, e.g. "changed path matches ..."
    tier: Literal["structured", "text"] = "structured"
    context_refs: list[str] = Field(default_factory=list)
    state: IntentionState = "pending"
    fired_count: int = 0
    expires_at: date | None = None
    store_path: str | None = None


class SearchHit(BaseModel):
    item: MemoryItem
    score: float
    matched_terms: list[str] = Field(default_factory=list)


class MemorySource(BaseModel):
    """A statement with provenance, as returned inside context packets."""

    statement: str
    source: str
    status: MemoryStatus
    updated_at: date | None = None


class CodeReference(BaseModel):
    file: str
    symbol: str | None = None
    reason: str


class Conflict(BaseModel):
    """Two sources that disagree. Never silently resolved — always surfaced."""

    sources: list[MemorySource]
    recommended_action: str


class Freshness(BaseModel):
    generated_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc)
    )
    repository_commit: str | None = None
    items_considered: int = 0


class TaskContext(BaseModel):
    """The packet get_task_context returns. Small on purpose: statements and
    pointers, never source code."""

    task_understanding: str
    architecture: list[MemorySource] = Field(default_factory=list)
    business_rules: list[str] = Field(default_factory=list)
    integration_rules: list[str] = Field(default_factory=list)
    gotchas: list[MemorySource] = Field(default_factory=list)
    relevant_code: list[CodeReference] = Field(default_factory=list)
    risks: list[str] = Field(default_factory=list)
    verification: list[str] = Field(default_factory=list)
    # Prospective memory. Everything above answers "what do we know"; this
    # answers "what did we promise to do when this happened".
    pending_intentions: list[PendingIntention] = Field(default_factory=list)
    conflicts: list[Conflict] = Field(default_factory=list)
    freshness: Freshness = Field(default_factory=Freshness)


class WhyCard(BaseModel):
    """Answer to why_code(file, symbol): the WHAT/WHY/WHY-THIS-WAY/GOTCHA card."""

    file: str
    symbol: str | None = None
    what: str
    why: str
    need: str | None = None  # the product requirement that forced it to exist
    why_this_way: str | None = None
    gotchas: list[str] = Field(default_factory=list)
    refs: list[str] = Field(default_factory=list)  # PRDs, tickets, issues
    source: str | None = None
    status: MemoryStatus
    updated_at: date | None = None
    stale: bool = False  # code changed after this memory was written


class StaleReport(BaseModel):
    item_id: str
    store_path: str
    reason: str  # e.g. "source file changed in 3 commits since source_commit"
