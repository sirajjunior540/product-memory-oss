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
]

MemoryStatus = Literal["verified", "proposed", "outdated"]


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
    tags: list[str] = Field(default_factory=list)
    # code_symbol items only:
    file: str | None = None
    symbol: str | None = None
    # body + provenance of the store file itself:
    content: str = ""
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
