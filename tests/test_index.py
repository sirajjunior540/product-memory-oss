"""Index + retrieval-quality tests.

The probe set is retrieval's 'done' gate against the demo store: real
questions must surface the right memory in the top 3. If a store edit breaks
a probe, retrieval regressed — fix ranking, not the probe.
"""

import pytest

from product_memory import config, index

DB = config.PACKAGE_ROOT / "tests" / "_test-index.sqlite"


@pytest.fixture(scope="module")
def built_index():
    n = index.build(config.STORE_DIR, DB)
    assert n >= 12, "demo corpus missing — check memory-store/orbitcart and memory-store/beacon"
    yield DB
    DB.unlink(missing_ok=True)


PROBES = [
    ("can we charge past what was captured", "domain-invariant-charged-equals-captured-minus-refunded"),
    ("why idempotency key comes from the client", "adr-0004-idempotency-keys-generated-client-side"),
    ("timeout retry double charged a customer", "incident-2025-11-double-capture"),
    ("do two promo codes multiply together", "integration-rule-promo-codes-stack-additively"),
    ("refund shows twice webhook beat the api response", "gotcha-refund-webhook-can-race-sync-response"),
    ("one tenant's blast delayed another tenant's password reset", "incident-2025-06-fifo-starvation"),
    ("why does a batch never mix two tenants notifications together", "architecture-batches-by-tenant-then-channel"),
    ("can a user mute security alerts", "product-rule-security-alerts-cannot-be-globally-muted"),
    ("how many times does a webhook retry before dead letter", "integration-rule-webhook-retry-backoff"),
    ("why round robin instead of order by enqueued_at", "code-symbol-next-batch-for-tenant"),
]


@pytest.mark.parametrize("query,expected_id", PROBES)
def test_probe(built_index, query, expected_id):
    ids = [h.item.id for h in index.search(query, limit=3, db_path=built_index)]
    assert expected_id in ids, f"{query!r} -> {ids}"


def test_filters(built_index):
    hits = index.search("webhook", project="orbitcart", types=["gotcha"], db_path=built_index)
    assert hits and all(
        h.item.project == "orbitcart" and h.item.type == "gotcha" for h in hits
    )


def test_verified_only(built_index):
    hits = index.search(
        "idempotency capture", verified_only=True, db_path=built_index
    )
    assert hits and all(h.item.status == "verified" for h in hits)


def test_lookup_symbol(built_index):
    hits = index.lookup_symbol(
        "orbitcart/payments/capture.py", "capture_payment", db_path=built_index
    )
    assert hits and hits[0].item.id == "code-symbol-capture-payment"


def test_empty_query(built_index):
    assert index.search("  --  ", db_path=built_index) == []


def test_proposed_item_excluded_from_verified_only(built_index):
    """The inbox demo item (BATCH_SIZE, status=proposed) must never satisfy
    a verified_only query — that's the trust gate holding at query time."""
    hits = index.search("batch size tuning", verified_only=True, db_path=built_index)
    assert all(h.item.id != "proposed-code-symbol-batch-size-tuning" for h in hits)


def test_semantic_tail_respects_filters(built_index):
    """The semantic recall tail must obey the same filters as the keyword
    query — when the clauses diverged, verified_only leaked unverified items."""
    from product_memory import semantic

    if not semantic.available():
        pytest.skip("run `pm embed` first")
    hits = index.search("dispatch tenant batching", verified_only=True,
                        hybrid=True, limit=10, db_path=built_index)
    assert all(h.item.status == "verified" for h in hits)
    typed = index.search("webhook", types=["gotcha"], hybrid=True, limit=10,
                         db_path=built_index)
    assert all(h.item.type == "gotcha" for h in typed)


def test_recall_only_never_reorders_keyword(built_index):
    """Precision guarantee: keyword order is preserved exactly, semantic
    finds only ever append below it."""
    from product_memory import semantic

    if not semantic.available():
        pytest.skip("run `pm embed` first")
    q = "capture payment idempotency"
    kw = [h.item.id for h in index.search(q, hybrid=False, limit=10, db_path=built_index)]
    hy = [h.item.id for h in index.search(q, hybrid=True, limit=10, db_path=built_index)]
    assert hy[:len(kw)] == kw
