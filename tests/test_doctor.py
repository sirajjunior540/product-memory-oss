"""`pm doctor` tests.

Doctor's own failure mode is crying wolf: a check that fires on healthy stores
trains its reader to ignore the run, and then the real finding scrolls past with
the noise. So these test the negative case as hard as the positive one — and the
severity split, since only errors fail the run.
"""

from datetime import date, timedelta
from pathlib import Path

import pytest

from product_memory import doctor
from product_memory.models import MemoryItem


def item(**kw) -> MemoryItem:
    base = dict(
        id="x", project="orbitcart", repository="orbitcart", type="gotcha",
        title="t", status="verified", content="body",
    )
    return MemoryItem(**{**base, **kw})


def levels(findings, check: str) -> list[str]:
    return [f.level for f in findings if f.check == check]


# ------------------------------------------------------------ domain rules


def test_unverified_rules_are_an_error_not_a_warning():
    """get_domain_rules filters verified_only and the instructions call it
    mandatory before money paths and auth, so an unverified invariant is silence
    on the highest-stakes question — not a lower-confidence answer."""
    items = [
        item(id="a", type="domain_invariant", status="verified"),
        item(id="b", type="domain_invariant", status="proposed"),
    ]
    found = doctor.domain_rule_visibility(items)
    assert levels(found, "domain-rules") == [doctor.ERROR]
    assert "1 of 2" in found[0].summary


def test_all_verified_rules_report_ok():
    items = [item(id="a", type="product_rule"), item(id="b", type="integration_rule")]
    assert levels(doctor.domain_rule_visibility(items), "domain-rules") == [doctor.OK]


def test_a_store_with_no_rules_is_not_a_problem():
    assert doctor.domain_rule_visibility([item()])[0].level == doctor.OK


# ---------------------------------------------------------------- backlog


def test_review_backlog_warns_only_past_a_quarter_of_the_store():
    small = [item(id=f"v{i}") for i in range(9)] + [item(id="p", status="proposed")]
    assert doctor.review_backlog(small)[0].level == doctor.OK
    big = [item(id=f"p{i}", status="proposed") for i in range(5)] + [item(id="v")]
    assert doctor.review_backlog(big)[0].level == doctor.WARN


# ---------------------------------------------------------------- secrets


def test_secret_scan_ignores_paths_and_prose():
    """The check that fired 17 times on the author's store, every one of them a
    file path. A secret scanner nobody believes is worse than none."""
    items = [
        item(id="a", content="see docs/VE-3967_manual_test_scenarios.md"),
        item(id="b", content="we rotate the API token every 90 days"),
        item(id="c", content="src/ledger/TASK_TRANSITIONS_v2.ts changed"),
    ]
    assert doctor.secret_scan(items)[0].level == doctor.OK


def test_secret_scan_still_catches_a_credential():
    items = [item(id="a", content="admin login is someuser/Hunter2!xyz")]
    found = doctor.secret_scan(items)
    assert found[0].level == doctor.ERROR and "a" in found[0].detail[0]


# ------------------------------------------------------------------ index


def test_duplicate_ids_are_an_error(tmp_path: Path):
    items = [
        item(id="dup", store_path=str(tmp_path / "one" / "dup.md")),
        item(id="dup", store_path=str(tmp_path / "two" / "dup.md")),
    ]
    found = doctor.index_health(items, db_path=tmp_path / "missing.sqlite")
    assert doctor.ERROR in levels(found, "index")
    assert any("duplicate" in f.summary for f in found)


def test_inbox_ids_do_not_count_as_duplicates(tmp_path: Path):
    """A proposal in _inbox deliberately shares its id with what it proposes to
    replace; index.build skips the inbox, so doctor must too."""
    items = [
        item(id="dup", store_path=str(tmp_path / "orbitcart" / "dup.md")),
        item(id="dup", store_path=str(tmp_path / "_inbox" / "dup.md")),
    ]
    found = doctor.index_health(items, db_path=tmp_path / "missing.sqlite")
    assert not any("duplicate" in f.summary for f in found)


def test_a_missing_index_is_an_error(tmp_path: Path):
    found = doctor.index_health([item()], db_path=tmp_path / "nope.sqlite")
    assert found[0].level == doctor.ERROR


# ------------------------------------------------------------- intentions


def test_no_intentions_is_not_a_finding():
    """Zero recorded obligations means the feature is unused, which is not a
    fault. Reporting it as one would be the first thing a reader learns to skip."""
    assert doctor.intention_health([item()])[0].level == doctor.OK


def test_an_intention_about_to_auto_retire_warns():
    from product_memory import intentions

    today = date(2026, 8, 26)
    obligation = item(
        id="i", type="intention", state="fired",
        trigger_type="date", trigger_resource="2026-08-01",
        expires_at=today + timedelta(days=30),
        fired_count=intentions.FIRE_LIMIT - 1,
    )
    found = doctor.intention_health([obligation], today=today)
    assert doctor.WARN in [f.level for f in found]
    assert any("auto-retirement" in f.summary for f in found)


# --------------------------------------------------------------- the run


def test_run_is_read_only_and_reports_every_check(tmp_path: Path):
    store = tmp_path / "memory-store" / "orbitcart" / "orbitcart"
    store.mkdir(parents=True)
    (store / "a.md").write_text(
        "---\nid: a\nproject: orbitcart\nrepository: orbitcart\n"
        "type: gotcha\ntitle: t\nstatus: verified\n---\nbody\n"
    )
    before = sorted(p.read_text() for p in store.rglob("*.md"))
    findings = doctor.run(store_dir=tmp_path / "memory-store")
    assert {f.check for f in findings} >= {"index", "registry", "anchors", "review"}
    assert sorted(p.read_text() for p in store.rglob("*.md")) == before


def test_a_broken_check_does_not_hide_the_others(monkeypatch, tmp_path: Path):
    def boom(_items):
        raise RuntimeError("check exploded")

    monkeypatch.setattr(doctor, "CHECKS", (("boom", boom), ("review", doctor.review_backlog)))
    findings = doctor.run(store_dir=tmp_path)
    assert [f.check for f in findings] == ["boom", "review"]
    assert findings[0].level == doctor.ERROR and "exploded" in findings[0].summary


def test_an_anchor_that_repeats_the_repo_name_is_not_dead(tmp_path: Path):
    """Both path conventions are legitimate. Checking only one reported every
    anchor in this project's own demo store as dead."""
    repo = tmp_path / "checkouts" / "orbitcart"
    (repo / "payments").mkdir(parents=True)
    (repo / "payments" / "capture.py").write_text("def capture_payment(): ...\n")
    assert doctor._anchor_exists(repo, "payments/capture.py")
    assert doctor._anchor_exists(repo, "orbitcart/payments/capture.py")
    assert not doctor._anchor_exists(repo, "payments/refund.py")
    # a file that moved elsewhere in the tree must still read as dead
    assert not doctor._anchor_exists(repo, "billing/capture.py")


# ---------------------------------------------------------------- branches


def test_no_branch_scoped_memories_is_not_a_finding():
    assert doctor.branch_scoped([item()])[0].level == doctor.OK


def test_unreconciled_branch_memories_warn_and_point_at_reconcile(monkeypatch):
    from product_memory import branches

    verdicts = {
        "m": branches.BranchStatus("m", "feature/x", branches.MERGED, "landed"),
        "a": branches.BranchStatus("a", "feature/y", branches.ABANDONED, "dropped"),
        "o": branches.BranchStatus("o", "feature/z", branches.OPEN, "in flight"),
    }
    monkeypatch.setattr(branches, "classify", lambda i: verdicts[i.id])
    found = doctor.branch_scoped([
        item(id="m", branch="feature/x"),
        item(id="a", branch="feature/y"),
        item(id="o", branch="feature/z"),
    ])
    warn = [f for f in found if f.level == doctor.WARN]
    assert len(warn) == 1
    assert "1 merged and 1 abandoned" in warn[0].summary
    assert "pm reconcile" in (warn[0].fix or "")
    # the in-flight one is reported, not warned about
    assert any(f.level == doctor.OK and "in flight" in f.summary for f in found)
