"""Bulk doc-tree import: the filters are the product here. If they regress,
noise floods the store and retrieval quality dies quietly."""

from pathlib import Path

import pytest

from product_memory import index
from product_memory.ingest import doc_tree


@pytest.fixture
def tree(tmp_path: Path) -> tuple[Path, Path]:
    root = tmp_path / "docs" / "_classified"
    for bucket in ("current", "needs-review", "archive"):
        (root / bucket).mkdir(parents=True)
    body = "x" * 200

    (root / "current" / "COMMISSION_MODEL.md").write_text(f"# Commission Model\n{body}")
    (root / "current" / "corsOriginMismatch.md").write_text(f"# CORS\n{body}")
    (root / "current" / "prefer-enum-initializers.md").write_text(
        f"# Rule\nThis rule enforces initializers.\n{body}"
    )
    (root / "current" / "AUTH_FIXED.md").write_text(f"# Authentication Error Fixed!\n{body}")
    (root / "archive" / "OLD_ARCH.md").write_text(f"# Legacy Dispatch Architecture\n{body}")
    (root / "current" / "stub.md").write_text("# tiny")
    (root / "needs-review" / "DUPE.md").write_text(f"# Commission Model\n{body}")
    return root, tmp_path


def test_filters(tree):
    root, repo_root = tree
    stats = doc_tree.run("beacon", "beacon", root, repo_root, dry_run=True)
    assert stats["vendored"] == 2, "chrome devtools + eslint rule docs"
    assert stats["too_short"] == 1
    assert stats["duplicate"] == 1, "same content under two buckets collapses"
    assert stats["session_reports"] == 1
    assert stats["imported"] == 3


def test_status_and_type_mapping(tree):
    root, repo_root = tree
    stats = doc_tree.run("beacon", "beacon", root, repo_root, dry_run=True)
    # archive -> outdated, session report -> worklog/outdated, rest proposed
    assert stats["by_status"]["outdated"] == 2
    assert stats["by_status"]["proposed"] == 1
    assert stats["by_type"]["worklog"] == 1
    assert stats["by_type"]["product_rule"] == 1  # COMMISSION_MODEL


def test_bulk_import_redacts_credentials(tmp_path):
    """Repo docs carry live credentials too. Every write path into the store
    must redact — the bulk importer must catch a credential dropped straight
    into an ops runbook, not just the ones on a curated literals list."""
    root = tmp_path / "docs"
    root.mkdir()
    (root / "OPS.md").write_text(
        "# Ops Runbook\nGrafana admin login is `Demo-Admin-2099` and the "
        "Ops UI admin secret is `Fake-Ops-71QZ!`.\n" + "x" * 200
    )
    stats = doc_tree.run("beacon", "beacon", root, tmp_path, dry_run=True)
    assert stats["redactions"] >= 2

    from product_memory.config import STORE_DIR
    from product_memory.ingest.doc_tree import _doc_id

    doc_tree.run("beacon", "beacon", root, tmp_path, dry_run=False)
    written = (STORE_DIR / "beacon" / "beacon" /
               f"{_doc_id('beacon', 'beacon', Path('docs/OPS.md'))}.md")
    try:
        text = written.read_text()
        assert "Demo-Admin-2099" not in text
        assert "Fake-Ops-71QZ" not in text
    finally:
        written.unlink(missing_ok=True)


def test_dry_run_writes_nothing(tree, tmp_path):
    root, repo_root = tree
    doc_tree.run("beacon", "beacon", root, repo_root, dry_run=True)
    assert not (tmp_path / "memory-store").exists()


def test_outdated_excluded_from_default_search():
    """Archive docs and session reports must not surface in normal retrieval."""
    db = index.DB_PATH
    hits = index.search("architecture", limit=40, db_path=db)
    assert hits, "index must be built — run `pm index`"
    assert all(h.item.status != "outdated" for h in hits)


def test_demo_store_is_clean():
    """CI guard, not a curated-literals check: re-run redaction over every
    committed item and assert it finds nothing. A public demo store should
    never need a secrets list in the first place — this proves it doesn't."""
    from product_memory.ingest.claude_memory import redact_secrets
    from product_memory.store import iter_items

    for item in iter_items():
        _, n = redact_secrets(item.content)
        assert n == 0, f"secret-shaped text in {item.id} — check before committing"


def test_dashboard_builds_valid_payload(tmp_path):
    """The dashboard embeds the store as JSON in a <script>; a stray closing
    tag in any memory would break out of it, so escaping is load-bearing."""
    import json
    import re

    from product_memory.dashboard import build

    out = tmp_path / "dash.html"
    path, n = build(out)
    text = path.read_text()
    payload = re.search(r"let DATA = (\{.*?\});\nconst SERVED", text, re.S).group(1)
    data = json.loads(payload)
    assert len(data["items"]) == n > 0
    assert "</script" not in payload.lower()
    assert all({"id", "project", "type", "status", "title"} <= set(i) for i in data["items"])
