"""Prospective-memory tests.

The bias here is deliberate: most of these assert that something does NOT
fire. A missed fire costs one forgotten obligation; a false fire costs the
reader's trust in every later fire, so the negative cases are the ones worth
guarding hardest.
"""

from datetime import date, timedelta

import pytest

from product_memory import intentions
from product_memory.models import MemoryItem

TODAY = date(2026, 8, 26)
FUTURE = date(2026, 12, 31)


def make(
    id_: str,
    trigger_type: str,
    resource: str,
    *,
    state: str = "pending",
    expires: date | None = FUTURE,
    fired: int = 0,
) -> MemoryItem:
    return MemoryItem(
        id=id_, project="orbitcart", repository="orbitcart", type="intention",
        title=f"intention {id_}", status="verified", state=state,
        trigger_type=trigger_type, trigger_resource=resource,
        expires_at=expires, fired_count=fired, content="WHEN: x\nDO: y",
    )


def fired_ids(items, **kw) -> set[str]:
    kw.setdefault("today", TODAY)
    return {p.id for p in intentions.activations(items, **kw)}


# ------------------------------------------------------------- path triggers


@pytest.mark.parametrize("resource,changed,hit", [
    ("orbitcart/payments/capture.py", "orbitcart/payments/capture.py", True),
    # partial path under a repo prefix — the common real shape
    ("payments/capture.py", "orbitcart/payments/capture.py", True),
    # directory trigger
    ("orbitcart/payments/", "orbitcart/payments/refund.py", True),
    ("payments/", "orbitcart/payments/refund.py", True),
    # glob
    ("orbitcart/payments/*.py", "orbitcart/payments/capture.py", True),
    ("payments/*.py", "orbitcart/payments/capture.py", True),
    # a bare basename must not match the same filename elsewhere
    ("capture.py", "orbitcart/payments/capture.py", False),
    # a partial path must not match a different directory
    ("payments/capture.py", "beacon/dispatch/capture.py", False),
    # a directory trigger must not match a similarly-named directory
    ("payments/", "orbitcart/billing/repayments/x.py", False),
    ("orbitcart/payments/", "orbitcart/payments-legacy/x.py", False),
])
def test_path_matching(resource, changed, hit):
    items = [make("i", "path", resource)]
    assert bool(fired_ids(items, paths=[changed])) is hit


def test_leading_dot_slash_is_normalised():
    items = [make("i", "path", "./orbitcart/payments/capture.py")]
    assert fired_ids(items, paths=["orbitcart/payments/capture.py"]) == {"i"}


# ----------------------------------------------------------- symbol triggers


def test_symbol_fires_only_for_its_own_symbol():
    items = [make("i", "symbol", "orbitcart/payments/capture.py::capture_payment")]
    paths = ["orbitcart/payments/capture.py"]
    assert fired_ids(items, paths=paths, symbols={"capture_payment"}) == {"i"}
    assert fired_ids(items, paths=paths, symbols={"build_receipt"}) == set()


def test_symbol_requires_its_own_file():
    items = [make("i", "symbol", "orbitcart/payments/capture.py::capture_payment")]
    assert fired_ids(
        items, paths=["beacon/dispatch/capture.py"], symbols={"capture_payment"}
    ) == set()


def test_symbol_degrades_when_the_diff_is_unknown():
    """symbols=None means "not observable" (the get_task_context path) and falls
    back to the path, saying so. symbols=set() means "observed, none of them"
    and must stay silent."""
    items = [make("i", "symbol", "orbitcart/payments/capture.py::capture_payment")]
    paths = ["orbitcart/payments/capture.py"]
    hits = intentions.activations(items, paths=paths, symbols=None, today=TODAY)
    assert [h.id for h in hits] == ["i"]
    assert "not verified" in hits[0].reason
    assert fired_ids(items, paths=paths, symbols=set()) == set()


# ------------------------------------------------------------- date triggers


def test_date_trigger_fires_on_and_after_its_date():
    items = [make("i", "date", "2026-09-01", expires=date(2026, 10, 1))]
    assert fired_ids(items, today=date(2026, 8, 31)) == set()
    assert fired_ids(items, today=date(2026, 9, 1)) == {"i"}
    assert fired_ids(items, today=date(2026, 9, 5)) == {"i"}


def test_unparseable_date_never_fires():
    assert fired_ids([make("i", "date", "next tuesday")]) == set()


# --------------------------------------------------------------- text tier


def test_task_text_is_a_second_tier_match():
    items = [make("i", "symbol", "orbitcart/payments/capture.py::capture_payment")]
    hits = intentions.activations(
        items, task="rewrite capture_payment for the new gateway", today=TODAY
    )
    assert [(h.id, h.tier) for h in hits] == [("i", "text")]
    assert not intentions.activations(
        items, task="add a health check endpoint", today=TODAY
    )


def test_structured_matches_sort_above_text_matches():
    items = [
        make("text-only", "path", "beacon/dispatch/scheduler.py"),
        make("structured", "path", "orbitcart/payments/capture.py"),
    ]
    hits = intentions.activations(
        items, paths=["orbitcart/payments/capture.py"],
        task="touching scheduler.py today", today=TODAY,
    )
    assert [h.id for h in hits] == ["structured", "text-only"]


# ------------------------------------------------------------- the two gates


def test_expired_and_closed_never_fire():
    items = [
        make("live", "path", "orbitcart/payments/capture.py"),
        make("expired", "path", "orbitcart/payments/capture.py",
             expires=date(2026, 1, 1)),
        make("done", "path", "orbitcart/payments/capture.py", state="done"),
        make("retired", "path", "orbitcart/payments/capture.py", state="retired"),
    ]
    assert fired_ids(items, paths=["orbitcart/payments/capture.py"]) == {"live"}


def test_a_fired_but_unresolved_intention_keeps_firing():
    items = [make("i", "path", "orbitcart/payments/capture.py",
                  state="fired", fired=2)]
    assert fired_ids(items, paths=["orbitcart/payments/capture.py"]) == {"i"}


# ------------------------------------------------------- store side, lifecycle


@pytest.fixture
def tmp_store(tmp_path, monkeypatch):
    monkeypatch.delenv("PM_REVIEW", raising=False)
    return tmp_path


def record(tmp_store, **kw):
    base = dict(
        title="Re-check the refund path", action="verify refunds reconcile",
        project="orbitcart", repository="orbitcart", trigger_type="path",
        trigger_resource="orbitcart/payments/capture.py",
        today=TODAY, store_dir=tmp_store,
    )
    return intentions.record(**{**base, **kw})


def test_record_writes_a_pending_intention_with_an_expiry(tmp_store):
    res = record(tmp_store)
    assert res["status"] == "recorded"
    assert res["expires_at"] == (TODAY + timedelta(days=90)).isoformat()
    items = intentions.all_intentions(store_dir=tmp_store)
    assert [i.state for i in items] == ["pending"]
    assert items[0].expires_at == TODAY + timedelta(days=90)
    assert items[0].content.startswith("WHEN:")


def test_expiry_is_never_open_ended(tmp_store):
    """The whole feature rests on obligations dying by themselves."""
    assert record(tmp_store, expires_in_days=10)["expires_at"] == "2026-09-05"
    date_res = record(tmp_store, trigger_type="date",
                      trigger_resource="2026-09-01", title="drop the flag")
    # a date trigger stops nagging DATE_TTL_DAYS after it comes due
    assert date_res["expires_at"] == "2026-10-01"


@pytest.mark.parametrize("kw,error", [
    ({"trigger_type": "state"}, "trigger_type"),
    ({"trigger_resource": "  "}, "trigger_resource"),
    ({"trigger_type": "date", "trigger_resource": "soon"}, "ISO"),
    ({"trigger_type": "symbol", "trigger_resource": "capture.py"}, "symbol"),
    ({"expires_at": "2020-01-01"}, "past"),
    ({"action": ""}, "required"),
])
def test_record_rejects_unusable_triggers(tmp_store, kw, error):
    res = record(tmp_store, **kw)
    assert res["status"] == "rejected" and error in res["error"]


def test_a_second_identical_intention_is_reported_not_duplicated(tmp_store):
    first = record(tmp_store)
    again = record(tmp_store)
    assert again["status"] == "duplicate" and again["id"] == first["id"]
    assert len(intentions.all_intentions(store_dir=tmp_store)) == 1


def test_resolve_closes_it_and_records_the_outcome(tmp_store):
    rec = record(tmp_store)
    res = intentions.resolve(rec["id"], note="refunds re-derived", today=TODAY,
                             store_dir=tmp_store)
    assert res["status"] == "done"
    item = intentions.all_intentions(store_dir=tmp_store)[0]
    assert item.state == "done"
    assert "RESOLVED 2026-08-26 (done): refunds re-derived" in item.content
    assert not intentions.live_intentions(today=TODAY, store_dir=tmp_store)
    # resolving twice is reported, not silently repeated
    assert intentions.resolve(rec["id"], store_dir=tmp_store)["status"] == "already_closed"


def test_resolve_does_not_change_trust(tmp_store):
    """A lifecycle transition must not launder a proposal into a verified fact."""
    rec = record(tmp_store)
    before = intentions.all_intentions(store_dir=tmp_store)[0]
    intentions.resolve(rec["id"], store_dir=tmp_store)
    after = intentions.all_intentions(store_dir=tmp_store)[0]
    assert (after.status, after.verified_by) == (before.status, before.verified_by)


def test_resolve_rejects_unknown_ids_and_bad_outcomes(tmp_store):
    assert intentions.resolve("nope", store_dir=tmp_store)["status"] == "unknown"
    rec = record(tmp_store)
    assert intentions.resolve(
        rec["id"], outcome="maybe", store_dir=tmp_store
    )["status"] == "rejected"


def test_sweep_retires_expired_and_over_fired(tmp_store):
    from product_memory import store as pm_store

    pm_store.write_item(make("gone", "path", "a/b.py",
                             expires=date(2026, 1, 1)), tmp_store)
    pm_store.write_item(make("noisy", "path", "a/b.py", state="fired",
                             fired=intentions.FIRE_LIMIT), tmp_store)
    pm_store.write_item(make("fine", "path", "a/b.py"), tmp_store)

    retired = {r["id"]: r["reason"] for r in
               intentions.sweep(today=TODAY, store_dir=tmp_store)}
    assert set(retired) == {"gone", "noisy"}
    assert "expired" in retired["gone"] and "too broad" in retired["noisy"]
    assert [i.id for i in intentions.live_intentions(today=TODAY, store_dir=tmp_store)] == ["fine"]


# ------------------------------------------------------------- activation IO


def test_fire_counts_the_event_and_retires_at_the_limit(tmp_store):
    rec = record(tmp_store)
    paths = ["orbitcart/payments/capture.py"]
    for expected in range(1, intentions.FIRE_LIMIT + 1):
        res = intentions.fire(paths=paths, project="orbitcart",
                              repository="orbitcart", today=TODAY,
                              store_dir=tmp_store)
        assert [f["id"] for f in res["fired"]] == [rec["id"]]
        assert res["fired"][0]["fired_count"] == expected
    # the limit reached: retired, and it stops firing from here
    item = intentions.all_intentions(store_dir=tmp_store)[0]
    assert item.state == "retired" and "too broad" in item.content
    after = intentions.fire(paths=paths, project="orbitcart",
                            repository="orbitcart", today=TODAY,
                            store_dir=tmp_store)
    assert after["fired"] == []


def test_dry_run_changes_nothing(tmp_store):
    record(tmp_store)
    res = intentions.fire(paths=["orbitcart/payments/capture.py"],
                          project="orbitcart", repository="orbitcart",
                          dry_run=True, today=TODAY, store_dir=tmp_store)
    assert len(res["fired"]) == 1
    assert intentions.all_intentions(store_dir=tmp_store)[0].fired_count == 0


def test_for_task_reports_without_counting_fires(tmp_store):
    """The read path is called several times a session; counting those would
    burn FIRE_LIMIT in an afternoon and churn the store in git."""
    record(tmp_store)
    for _ in range(3):
        hits = intentions.for_task(
            "change how capture works", paths=["orbitcart/payments/capture.py"],
            project="orbitcart", today=TODAY, store_dir=tmp_store,
        )
        assert len(hits) == 1
    item = intentions.all_intentions(store_dir=tmp_store)[0]
    assert (item.fired_count, item.state) == (0, "pending")


def test_pm_review_still_queues_intentions(tmp_store, monkeypatch):
    monkeypatch.setenv("PM_REVIEW", "1")
    res = record(tmp_store)
    assert res["status"] == "proposed"
    assert "_inbox" in res["path"]
    # queued, but still live: an obligation awaiting review is still an
    # obligation, and hiding it would lose the fire it was written for
    assert len(intentions.live_intentions(today=TODAY, store_dir=tmp_store)) == 1
