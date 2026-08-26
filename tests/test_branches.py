"""Branch-scoped memory tests, against a real git repository.

The whole feature is a set of claims about what git says, so mocking git would
test the mock. These build an actual repo, branch it, merge or delete the branch,
and check the verdict.
"""

import subprocess
from datetime import date
from pathlib import Path

import pytest

from product_memory import branches
from product_memory.models import MemoryItem

TODAY = date(2026, 8, 26)


def git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True, text=True, check=True,
    ).stdout.strip()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    r = tmp_path / "checkout"
    r.mkdir()
    git(r, "init", "-q", "-b", "main")
    git(r, "config", "user.email", "t@example.com")
    git(r, "config", "user.name", "t")
    (r / "capture.py").write_text("def capture(): ...\n")
    git(r, "add", "-A")
    git(r, "commit", "-q", "-m", "base")
    return r


@pytest.fixture
def store(tmp_path: Path) -> Path:
    d = tmp_path / "memory-store"
    d.mkdir()
    return d


@pytest.fixture(autouse=True)
def point_registry_at_the_fixture(monkeypatch, repo):
    monkeypatch.setattr(branches, "repo_path", lambda p, r: repo)


def note(store: Path, **kw) -> MemoryItem:
    base = dict(
        id="code-symbol-capture", project="demo", repository="demo",
        type="code_symbol", title="capture", status="verified",
        file="capture.py", symbol="capture", content="WHAT: captures",
    )
    item = MemoryItem(**{**base, **kw})
    from product_memory.store import write_item
    path = write_item(item, store)
    return item.model_copy(update={"store_path": str(path)})


# ------------------------------------------------------------ capture time


def test_the_default_branch_is_not_recorded(repo):
    """Scoping every note written on main would penalise the whole store."""
    assert branches.current_branch("demo", "demo") is None


def test_a_feature_branch_is_recorded(repo):
    git(repo, "checkout", "-q", "-b", "feature/x")
    assert branches.current_branch("demo", "demo") == "feature/x"


def test_detached_head_records_nothing(repo):
    git(repo, "checkout", "-q", "--detach")
    assert branches.current_branch("demo", "demo") is None


def test_default_branch_detection(repo):
    assert branches.default_branch(repo) == "main"


# -------------------------------------------------------------- verdicts


def test_open_while_the_branch_is_unmerged(repo, store):
    git(repo, "checkout", "-q", "-b", "feature/x")
    (repo / "capture.py").write_text("def capture(x): ...\n")
    git(repo, "commit", "-qam", "wip")
    item = note(store, branch="feature/x", source_commit=git(repo, "rev-parse", "--short", "HEAD"))
    assert branches.classify(item).verdict == branches.OPEN


def test_merged_once_the_branch_lands(repo, store):
    git(repo, "checkout", "-q", "-b", "feature/x")
    (repo / "capture.py").write_text("def capture(x): ...\n")
    git(repo, "commit", "-qam", "wip")
    sha = git(repo, "rev-parse", "--short", "HEAD")
    git(repo, "checkout", "-q", "main")
    git(repo, "merge", "-q", "--no-ff", "-m", "merge", "feature/x")
    item = note(store, branch="feature/x", source_commit=sha)
    verdict = branches.classify(item)
    assert verdict.verdict == branches.MERGED, verdict.reason


def test_merged_is_still_detected_after_the_branch_is_deleted(repo, store):
    """The common case: GitHub deletes the branch on merge. `source_commit` is
    what survives, which is why it is captured at write time."""
    git(repo, "checkout", "-q", "-b", "feature/x")
    (repo / "capture.py").write_text("def capture(x): ...\n")
    git(repo, "commit", "-qam", "wip")
    sha = git(repo, "rev-parse", "--short", "HEAD")
    git(repo, "checkout", "-q", "main")
    git(repo, "merge", "-q", "--no-ff", "-m", "merge", "feature/x")
    git(repo, "branch", "-q", "-D", "feature/x")
    item = note(store, branch="feature/x", source_commit=sha)
    assert branches.classify(item).verdict == branches.MERGED


def test_abandoned_when_the_branch_is_dropped_unmerged(repo, store):
    git(repo, "checkout", "-q", "-b", "feature/doomed")
    (repo / "capture.py").write_text("def capture(y): ...\n")
    git(repo, "commit", "-qam", "wip")
    sha = git(repo, "rev-parse", "--short", "HEAD")
    git(repo, "checkout", "-q", "main")
    git(repo, "branch", "-q", "-D", "feature/doomed")
    item = note(store, branch="feature/doomed", source_commit=sha)
    verdict = branches.classify(item)
    assert verdict.verdict == branches.ABANDONED, verdict.reason


def test_unknown_rather_than_guessed(repo, store, monkeypatch):
    monkeypatch.setattr(branches, "repo_path", lambda p, r: None)
    item = note(store, branch="feature/x")
    assert branches.classify(item).verdict == branches.UNKNOWN


# ------------------------------------------------------------- reconcile


def test_reconcile_promotes_a_merged_memory(repo, store):
    git(repo, "checkout", "-q", "-b", "feature/x")
    (repo / "capture.py").write_text("def capture(x): ...\n")
    git(repo, "commit", "-qam", "wip")
    sha = git(repo, "rev-parse", "--short", "HEAD")
    git(repo, "checkout", "-q", "main")
    git(repo, "merge", "-q", "--no-ff", "-m", "merge", "feature/x")
    note(store, branch="feature/x", source_commit=sha)

    result = branches.reconcile(today=TODAY, store_dir=store)
    assert len(result[branches.MERGED]) == 1

    from product_memory.store import iter_items
    item = next(iter_items(store))
    assert item.branch is None                        # scope dropped
    assert item.source_commit != sha                  # re-anchored to main
    assert "MERGED 2026-08-26" in item.content
    assert item.status == "verified"                  # trust unchanged


def test_reconcile_marks_an_abandoned_memory_outdated_but_keeps_it(repo, store):
    """Never deleted: 'we tried this and dropped it' is worth finding, and the
    next person to propose that design deserves the note."""
    git(repo, "checkout", "-q", "-b", "feature/doomed")
    (repo / "capture.py").write_text("def capture(y): ...\n")
    git(repo, "commit", "-qam", "wip")
    sha = git(repo, "rev-parse", "--short", "HEAD")
    git(repo, "checkout", "-q", "main")
    git(repo, "branch", "-q", "-D", "feature/doomed")
    note(store, branch="feature/doomed", source_commit=sha)

    result = branches.reconcile(today=TODAY, store_dir=store)
    assert len(result[branches.ABANDONED]) == 1

    from product_memory.store import iter_items
    items = list(iter_items(store))
    assert len(items) == 1                            # still there
    assert items[0].status == "outdated"
    assert "ABANDONED 2026-08-26" in items[0].content


def test_dry_run_writes_nothing(repo, store):
    git(repo, "checkout", "-q", "-b", "feature/x")
    (repo / "capture.py").write_text("def capture(x): ...\n")
    git(repo, "commit", "-qam", "wip")
    sha = git(repo, "rev-parse", "--short", "HEAD")
    git(repo, "checkout", "-q", "main")
    git(repo, "merge", "-q", "--no-ff", "-m", "merge", "feature/x")
    note(store, branch="feature/x", source_commit=sha)

    before = [p.read_text() for p in store.rglob("*.md")]
    result = branches.reconcile(dry_run=True, today=TODAY, store_dir=store)
    assert len(result[branches.MERGED]) == 1
    assert [p.read_text() for p in store.rglob("*.md")] == before


def test_an_open_branch_is_left_alone(repo, store):
    git(repo, "checkout", "-q", "-b", "feature/x")
    (repo / "capture.py").write_text("def capture(x): ...\n")
    git(repo, "commit", "-qam", "wip")
    note(store, branch="feature/x",
         source_commit=git(repo, "rev-parse", "--short", "HEAD"))
    before = [p.read_text() for p in store.rglob("*.md")]
    result = branches.reconcile(today=TODAY, store_dir=store)
    assert len(result[branches.OPEN]) == 1
    assert [p.read_text() for p in store.rglob("*.md")] == before


# --------------------------------------------------------------- ranking


def test_a_branch_scoped_memory_ranks_below_an_identical_unscoped_one(tmp_path):
    from product_memory import index

    store = tmp_path / "store" / "demo" / "demo"
    store.mkdir(parents=True)
    body = "WHY THIS WAY: the gateway idempotency header is the source of truth"
    for name, extra in (("plain", ""), ("scoped", "branch: feature/x\n")):
        (store / f"{name}.md").write_text(
            f"---\nid: {name}\nproject: demo\nrepository: demo\n"
            f"type: code_symbol\ntitle: capture\nstatus: verified\n{extra}"
            f"---\n{body}\n"
        )
    db = tmp_path / "i.sqlite"
    index.build(tmp_path / "store", db)
    ids = [h.item.id for h in index.search(
        "gateway idempotency header source of truth", hybrid=False, db_path=db)]
    assert ids == ["plain", "scoped"], ids
