"""Paths and project registry.

The registry (projects.yaml) maps project ids -> repositories -> disk paths and
role corrections, so retrieval can filter by project/repo and staleness checks
can find the right git checkout.
"""

from __future__ import annotations

from pathlib import Path

import yaml

PACKAGE_ROOT = Path(__file__).resolve().parent.parent
STORE_DIR = PACKAGE_ROOT / "memory-store"
INBOX_DIR = STORE_DIR / "_inbox"
DB_PATH = PACKAGE_ROOT / "index.sqlite"
PROJECTS_FILE = PACKAGE_ROOT / "projects.yaml"


def load_registry() -> dict:
    """Load projects.yaml. Returns {"projects": {id: {...}}}."""
    with PROJECTS_FILE.open() as f:
        return yaml.safe_load(f)


def repo_path(project: str, repository: str) -> Path | None:
    """Resolve a repository's local checkout path from the registry."""
    registry = load_registry()
    repo = registry["projects"].get(project, {}).get("repositories", {}).get(repository)
    if repo and "path" in repo:
        return Path(repo["path"]).expanduser()
    return None
