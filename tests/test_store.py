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


def _item(**kw):
    base = dict(
        id="code-symbol-decide", project="orbitcart", repository="orbitcart",
        type="code_symbol", title="decide", status="proposed",
        content="WHAT: sizes one candidate",
    )
    return MemoryItem(**{**base, **kw})


def test_same_id_under_a_different_repo_is_suffixed_not_duplicated(tmp_path: Path):
    """The bug that broke `pm index` for weeks: the same three notes were
    written under repository 'checkout' and again under 'acme/checkout',
    so two files claimed one id and index.build refused the whole rebuild.
    """
    from product_memory.store import write_verified

    first = write_verified(_item(), verified_by="auto", store_dir=tmp_path)
    second = write_verified(
        _item(repository="acme/orbitcart"), verified_by="auto",
        store_dir=tmp_path,
    )
    assert first != second
    ids = sorted(i.id for i in iter_items(tmp_path))
    assert ids == ["code-symbol-decide", "code-symbol-decide-2"]
    # both notes survive — which one is right is not the writer's call
    assert len(ids) == len(set(ids))


def test_rewriting_the_same_note_in_place_still_overwrites(tmp_path: Path):
    """Suffixing must not fire for a genuine update: same project and
    repository is the same note, and updating it is the whole point of
    write_item being idempotent by id."""
    from product_memory.store import write_verified

    first = write_verified(_item(), verified_by="auto", store_dir=tmp_path)
    again = write_verified(
        _item(content="WHAT: revised"), verified_by="auto", store_dir=tmp_path
    )
    assert first == again
    items = list(iter_items(tmp_path))
    assert len(items) == 1 and "revised" in items[0].content
