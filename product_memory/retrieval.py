"""Packet assembly: turn ranked SearchHits into the structured contexts the
MCP tools return. Deterministic — no LLM. Statements + pointers, never code.

Source-of-truth priority (embedded in server instructions, enforced here by
ordering and by surfacing conflicts instead of resolving them):
  current code/migrations/tests > deployed commit > verified ADRs >
  verified rules > runbooks > confirmed incident fixes > summaries > notes.
"""

from __future__ import annotations

import re
import subprocess

from . import index, intentions
from .config import repo_path
from .models import (
    CodeReference,
    Freshness,
    MemoryItem,
    MemorySource,
    TaskContext,
    WhyCard,
)

# Caps keep packets small; raising them is a design decision, not a tweak.
MAX_PER_SCOPE = 6
MAX_CODE_REFS = 8

_SCOPES: dict[str, list[str]] = {
    "architecture": ["architecture", "adr"],
    "business_rules": ["product_rule", "domain_invariant"],
    "integration_rules": ["integration_rule"],
    "gotchas": ["gotcha", "incident"],
    "code": ["code_symbol"],
    "risks": ["risk"],
    "verification": ["verification"],
}


def _as_source(item: MemoryItem) -> MemorySource:
    return MemorySource(
        statement=item.title,
        source=item.source or item.store_path or item.id,
        status=item.status,
        updated_at=item.updated_at,
    )


def _repo_commit(project: str | None, repository: str | None) -> str | None:
    if not project or not repository:
        return None
    repo = repo_path(project, repository)
    if repo is None or not repo.exists():
        return None
    try:
        return subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "--short", "HEAD"],
            capture_output=True, text=True, timeout=10, check=True,
        ).stdout.strip()
    except subprocess.SubprocessError:
        return None


def build_task_context(
    task: str,
    *,
    project: str | None = None,
    repository: str | None = None,
    paths: list[str] | None = None,
    incident_id: str | None = None,
) -> TaskContext:
    """Query the index per scope and assemble a compact TaskContext packet.

    Also the activation point for prospective memory: the `paths` a caller
    already passes describe an event, so any open intention triggered by those
    paths rides back in `pending_intentions`. Read-only — see
    `intentions.for_task` for why this path does not count fires.

    Conflict detection between memory statements arrives with Phase 4 (needs
    verification metadata density); until then `conflicts` stays empty and
    agents are instructed to report memory-vs-code disagreements themselves.
    """
    index.ensure()
    query = " ".join([task, *(paths or []), incident_id or ""]).strip()

    per_scope: dict[str, list[MemoryItem]] = {}
    considered = 0
    for scope, types in _SCOPES.items():
        limit = MAX_CODE_REFS if scope == "code" else MAX_PER_SCOPE
        hits = index.search(
            query, project=project, repository=repository, types=types, limit=limit
        )
        per_scope[scope] = [h.item for h in hits]
        considered += len(hits)

    return TaskContext(
        task_understanding=task,
        architecture=[_as_source(i) for i in per_scope["architecture"]],
        business_rules=[i.title for i in per_scope["business_rules"]],
        integration_rules=[i.title for i in per_scope["integration_rules"]],
        gotchas=[_as_source(i) for i in per_scope["gotchas"]],
        relevant_code=[
            CodeReference(file=i.file or "", symbol=i.symbol, reason=i.title)
            for i in per_scope["code"] if i.file
        ],
        risks=[i.title for i in per_scope["risks"]],
        verification=[i.title for i in per_scope["verification"]],
        pending_intentions=intentions.for_task(
            task, paths=paths, project=project, repository=repository
        ),
        freshness=Freshness(
            repository_commit=_repo_commit(project, repository),
            items_considered=considered,
        ),
    )


_SECTION_RE = re.compile(
    r"^(WHAT|WHY THIS WAY|WHY|NEED|GOTCHAS?|REFS?)\s*:\s*",
    re.IGNORECASE | re.MULTILINE,
)


def _split_sections(content: str) -> dict[str, str]:
    """Split a code_symbol body on WHAT:/WHY:/WHY THIS WAY:/GOTCHA: markers."""
    sections: dict[str, str] = {}
    matches = list(_SECTION_RE.finditer(content))
    for i, m in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else len(content)
        key = m.group(1).upper().rstrip("S")
        sections[key] = content[m.end():end].strip()
    return sections


def _symbol_is_stale(item: MemoryItem) -> bool:
    if not item.source_commit or not item.file:
        return False
    repo = repo_path(item.project, item.repository or "")
    if repo is None or not repo.exists():
        return False
    try:
        out = subprocess.run(
            ["git", "-C", str(repo), "log", "--oneline",
             f"{item.source_commit}..HEAD", "--", item.file],
            capture_output=True, text=True, timeout=15, check=True,
        ).stdout.strip()
    except subprocess.SubprocessError:
        return False
    return bool(out)


def build_why_card(file: str, symbol: str | None = None) -> WhyCard | None:
    """Resolve a code_symbol memory into a WhyCard, flagging staleness when
    the anchored file changed after source_commit."""
    index.ensure()
    hits = index.lookup_symbol(file, symbol)
    if not hits:
        return None
    item = hits[0].item
    sections = _split_sections(item.content)
    # Requirement links come from the item's refs plus any REFS: body section,
    # so a card always points back at the PRD/ticket that asked for the work.
    refs = list(item.refs)
    if sections.get("REF"):
        refs += [r.strip() for r in re.split(r"[,\n]", sections["REF"]) if r.strip()]

    return WhyCard(
        file=item.file or file,
        symbol=item.symbol,
        what=sections.get("WHAT", item.content[:400]),
        why=sections.get("WHY", ""),
        need=sections.get("NEED"),
        why_this_way=sections.get("WHY THIS WAY"),
        gotchas=[sections["GOTCHA"]] if sections.get("GOTCHA") else [],
        refs=refs,
        source=item.source,
        status=item.status,
        updated_at=item.updated_at,
        stale=_symbol_is_stale(item),
    )


def recent_work(project: str | None = None, since: str | None = None) -> list[dict]:
    """Worklog query: what did we do and why, newest first."""
    index.ensure()
    items = index.list_items(types=["worklog"], project=project, since=since, limit=30)
    return [
        {
            "date": i.updated_at.isoformat() if i.updated_at else None,
            "project": i.project,
            "repository": i.repository,
            "title": i.title,
            "detail": i.content,
            "source": i.source,
        }
        for i in items
    ]


def project_overview(project: str, repository: str | None = None) -> dict:
    """Registry entry + the project's architecture/adr items."""
    from .config import load_registry

    index.ensure()
    registry = load_registry()
    cfg = registry["projects"].get(project)
    if cfg is None:
        return {"error": f"unknown project {project!r}",
                "known": sorted(registry["projects"])}
    items = index.list_items(
        types=["architecture", "adr", "runbook"],
        project=project, repository=repository, limit=40,
    )
    return {
        "project": project,
        "description": cfg.get("description", "").strip(),
        "repositories": {
            name: {k: v for k, v in (rcfg or {}).items() if k != "path"}
            for name, rcfg in (cfg.get("repositories") or {}).items()
        },
        "memory": [
            {"id": i.id, "type": i.type, "title": i.title, "status": i.status}
            for i in items
        ],
    }
