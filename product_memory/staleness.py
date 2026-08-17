"""Staleness detection — the defense against the #1 failure mode (a wrong
'verified' memory reads as authoritative).

An item is stale when the thing it describes changed after the memory was
written: its anchored file (code_symbol) or source doc has commits after
source_commit. Items without an anchor+commit can't be checked; they are
reported only when include_unanchored=True (imported seed items mostly lack
commits, so the default report stays actionable).
"""

from __future__ import annotations

import subprocess

from .config import repo_path
from .models import StaleReport
from .store import iter_items


def _anchor(item) -> str | None:
    if item.file:
        return item.file
    if item.source and "/" in item.source and not item.source.startswith(("PR ", "http")):
        return item.source
    return None


def stale_items(
    project: str | None = None, include_unanchored: bool = False
) -> list[StaleReport]:
    """Diff each item's source_commit against current git history of its anchor."""
    reports: list[StaleReport] = []
    for item in iter_items():
        if project and item.project != project:
            continue
        anchor = _anchor(item)
        if not anchor or not item.source_commit:
            if include_unanchored:
                reports.append(StaleReport(
                    item_id=item.id, store_path=item.store_path or "",
                    reason="unanchored: no source_commit and/or no file anchor",
                ))
            continue
        repo = repo_path(item.project, item.repository or "")
        if repo is None or not repo.exists():
            reports.append(StaleReport(
                item_id=item.id, store_path=item.store_path or "",
                reason=f"repo checkout not found for {item.project}/{item.repository}",
            ))
            continue
        try:
            out = subprocess.run(
                ["git", "-C", str(repo), "log", "--oneline",
                 f"{item.source_commit}..HEAD", "--", anchor],
                capture_output=True, text=True, timeout=15, check=True,
            ).stdout.strip()
        except subprocess.SubprocessError as exc:
            reports.append(StaleReport(
                item_id=item.id, store_path=item.store_path or "",
                reason=f"git check failed: {exc}",
            ))
            continue
        if out:
            n = len(out.splitlines())
            reports.append(StaleReport(
                item_id=item.id, store_path=item.store_path or "",
                reason=f"{anchor} changed in {n} commit(s) since {item.source_commit}",
            ))
    return reports
