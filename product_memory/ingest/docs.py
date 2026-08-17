"""Import curated repo docs as memory items that POINT at the docs.

Memory never forks documentation: items store the doc's title + a short
excerpt + the source path, stamped with the repo HEAD commit so `pm stale`
can detect when the doc moved on. Sources come from projects.yaml
`doc_sources` (files or directories of .md files).
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

from ..config import load_registry, repo_path
from ..models import MemoryItem
from ..store import write_item

EXCERPT_CHARS = 600


def _head_commit(repo: Path) -> str | None:
    try:
        return subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "--short", "HEAD"],
            capture_output=True, text=True, timeout=10, check=True,
        ).stdout.strip()
    except subprocess.SubprocessError:
        return None


def _doc_item(project: str, repository: str, repo: Path, doc: Path, commit: str | None) -> MemoryItem:
    rel = doc.relative_to(repo)
    text = doc.read_text(encoding="utf-8", errors="replace")
    heading = next(
        (line.lstrip("# ").strip() for line in text.splitlines() if line.startswith("#")),
        doc.stem,
    )
    excerpt = re.sub(r"\n{3,}", "\n\n", text[:EXCERPT_CHARS]).strip()
    # Scoped by project+repo: the path alone is not unique across repos, and
    # a collision silently replaced one memory with another at index time.
    slug = re.sub(r"[^a-z0-9]+", "-", f"{project}-{repository}-{rel}".lower()).strip("-")
    is_planning = "planning" in rel.parts
    return MemoryItem(
        id=f"doc-{slug}",
        project=project,
        repository=repository,
        type="adr" if is_planning else "architecture",
        title=heading[:200],
        status="proposed",
        source=str(rel),
        source_commit=commit,
        tags=[w for w in slug.split("-") if len(w) > 2][:8],
        content=f"{excerpt}\n\n[pointer] Full detail: {rel} — this item is a "
                "summary, the doc is the source.",
    )


def run(project: str, repository: str, dry_run: bool = True) -> dict:
    """Walk doc_sources for the repo; one pointer-item per markdown doc."""
    registry = load_registry()
    repo_cfg = registry["projects"][project]["repositories"][repository]
    repo = repo_path(project, repository)
    if repo is None or not repo.exists():
        raise FileNotFoundError(f"repo checkout not found: {project}/{repository}")

    commit = _head_commit(repo)
    created: list[str] = []
    missing: list[str] = []
    for source in repo_cfg.get("doc_sources", []):
        target = repo / source
        if target.is_dir():
            docs = sorted(target.glob("*.md"))
        elif target.exists():
            docs = [target]
        else:
            # Fail loud: a registry path that no longer exists means the repo
            # moved the doc and memory is silently losing a source.
            missing.append(source)
            continue
        for doc in docs:
            item = _doc_item(project, repository, repo, doc, commit)
            if not dry_run:
                write_item(item)
            created.append(item.id)
    return {"created": created, "commit": commit, "missing": missing}
