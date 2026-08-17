"""Phase 0 smoke tests: the data contract and store parsing work end to end
on the real seed item. Phase 1 adds index/search/staleness tests."""

from pathlib import Path

import pytest

from product_memory import config
from product_memory.models import MemoryItem, TaskContext, WhyCard
from product_memory.store import iter_items, parse_item

SEED = (
    config.STORE_DIR
    / "orbitcart"
    / "orbitcart"
    / "code-symbol-capture-payment.md"
)


def test_parse_seed_item():
    item = parse_item(SEED)
    assert item.id == "code-symbol-capture-payment"
    assert item.type == "code_symbol"
    assert item.status == "verified"
    assert item.symbol == "capture_payment"
    assert "WHY THIS WAY" in item.content
    assert item.store_path == str(SEED)


def test_iter_items_skips_inbox(tmp_path: Path):
    store = tmp_path / "memory-store"
    (store / "orbitcart").mkdir(parents=True)
    (store / "_inbox").mkdir()
    (store / "orbitcart" / "a.md").write_text(SEED.read_text())
    (store / "_inbox" / "b.md").write_text(SEED.read_text())
    items = list(iter_items(store))
    assert len(items) == 1
    assert len(list(iter_items(store, include_inbox=True))) == 2


def test_missing_frontmatter_rejected(tmp_path: Path):
    bad = tmp_path / "bad.md"
    bad.write_text("no frontmatter here")
    with pytest.raises(ValueError, match="frontmatter"):
        parse_item(bad)


def test_registry_resolves_this_repo():
    path = config.repo_path("orbitcart", "orbitcart")
    assert path is not None and path.exists()


def test_packet_models_have_safe_defaults():
    ctx = TaskContext(task_understanding="x")
    assert ctx.conflicts == [] and ctx.freshness.items_considered == 0
    card = WhyCard(file="a.py", what="w", why="y", status="proposed")
    assert card.stale is False


def test_invalid_type_rejected():
    with pytest.raises(Exception):
        MemoryItem(id="x", project="orbitcart", type="essay", title="t")
