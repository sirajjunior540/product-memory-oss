"""Retrieval-layer tests: packet assembly, why cards, worklog, overview."""

from product_memory import retrieval


def test_task_context_packet():
    ctx = retrieval.build_task_context(
        "why is dispatch batched per tenant",
        project="beacon",
        repository="beacon",
    )
    statements = [s.statement for s in ctx.architecture]
    assert any("tenant" in s.lower() for s in statements), statements
    assert ctx.freshness.items_considered > 0
    assert ctx.freshness.repository_commit  # demo repo is a live checkout
    assert len(ctx.architecture) <= retrieval.MAX_PER_SCOPE
    assert len(ctx.relevant_code) <= retrieval.MAX_CODE_REFS


def test_why_card_sections():
    card = retrieval.build_why_card(
        "orbitcart/payments/capture.py",
        "capture_payment",
    )
    assert card is not None
    assert card.symbol == "capture_payment"
    assert "capture" in card.what.lower()
    assert "authorize" in card.why.lower() or "money" in card.why.lower()
    assert card.why_this_way and "idempotency" in card.why_this_way.lower()
    assert card.gotchas and "captures twice" in card.gotchas[0].lower()
    assert card.stale is False  # no source_commit -> unverifiable, not stale


def test_why_card_carries_requirement_links(tmp_path):
    """A card must point back at the PRD/ticket that asked for the work —
    a docstring says what code does, refs say why it was needed at all."""
    from product_memory import index
    from product_memory.models import MemoryItem
    from product_memory.store import write_item

    store = tmp_path / "store"
    write_item(MemoryItem(
        id="sym-refs-test", project="orbitcart", repository="orbitcart",
        type="code_symbol", title="t", status="verified",
        file="a/b.py", symbol="fn",
        refs=["docs/planning/epic-08-brief.md"],
        content="WHAT: does a thing\n\nNEED: customers asked for X\n\n"
                "WHY: bug #12\n\nREFS: #1234, VE-5618\n\nGOTCHA: careful",
    ), store)
    db = tmp_path / "i.sqlite"
    index.build(store, db)

    hits = index.lookup_symbol("a/b.py", "fn", db_path=db)
    item = hits[0].item
    sections = retrieval._split_sections(item.content)
    assert sections["NEED"] == "customers asked for X"
    # frontmatter refs and body REFS: merge into one list on the card
    body_refs = [r.strip() for r in sections["REF"].split(",")]
    assert body_refs == ["#1234", "VE-5618"]
    assert item.refs == ["docs/planning/epic-08-brief.md"]


def test_why_card_unknown_symbol():
    assert retrieval.build_why_card("no/such/file.py", "nope") is None


def test_recent_work():
    entries = retrieval.recent_work(project="beacon")
    assert entries and entries[0]["title"].startswith("Migrated dispatch queue")
    assert entries[0]["date"] == "2025-10-01"


def test_project_overview():
    ov = retrieval.project_overview("beacon", "beacon")
    assert "tenant" in ov["description"].lower()
    assert ov["memory"], "expected architecture items"
    # registry paths must not leak into overview payloads
    assert all("path" not in r for r in ov["repositories"].values())


def test_project_overview_unknown():
    ov = retrieval.project_overview("nope")
    assert "error" in ov and "beacon" in ov["known"]
