"""Reconciling branch-scoped memories with the default branch.

A memory written on a feature branch describes code that does not exist on the
default branch yet. Returned from `why_code` it reads exactly as authoritative as
one that does — the mirror image of staleness: wrong about the present rather
than about the past. Both make a confident note incorrect; they need opposite
remedies, which is why `source_commit` alone cannot cover this. If a branch is
abandoned, staleness reports "the file changed since source_commit", which sounds
like *re-verify this* when the truth is *this was never adopted*.

So `branch` is recorded at write time, and this module answers the only question
that matters afterwards — did that work land?

  merged     the note is now true of the default branch. Promote it: clear the
             scope and re-anchor source_commit to the default branch's tip, so
             staleness starts measuring from where the code actually is.
  abandoned  it describes code that will never exist. Mark it `outdated` —
             excluded from answers, kept in the store. NEVER deleted: "we tried
             this and dropped it" is often the most valuable note there is, and
             the next person to propose that design deserves to find it.
  open       still in flight. Leave it scoped and penalised.
  unknown    no checkout, or nothing to measure from. Reported, not guessed at.

Git answers all of it locally and cheaply, with no new state source — which is
what makes this worth doing while state-based triggers are not.
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from .config import STORE_DIR, repo_path
from .models import MemoryItem
from .store import iter_items, serialize_item, write_item

MERGED, ABANDONED, OPEN, UNKNOWN = "merged", "abandoned", "open", "unknown"

# Treated as "not a feature branch", so nothing is recorded for them.
DEFAULT_NAMES = ("main", "master", "trunk", "develop")


def _git(repo: Path, *args: str) -> tuple[int, str]:
    try:
        proc = subprocess.run(
            ["git", "-C", str(repo), *args],
            capture_output=True, text=True, timeout=15,
        )
        return proc.returncode, proc.stdout.strip()
    except (subprocess.SubprocessError, OSError):
        return 1, ""


def default_branch(repo: Path) -> str:
    """The repo's default branch: what origin points at, else a known name."""
    rc, out = _git(repo, "symbolic-ref", "--quiet", "refs/remotes/origin/HEAD")
    if rc == 0 and out:
        return out.rsplit("/", 1)[-1]
    for name in DEFAULT_NAMES:
        rc, _ = _git(repo, "rev-parse", "--verify", "--quiet", name)
        if rc == 0:
            return name
    return "main"


def current_branch(project: str, repository: str | None) -> str | None:
    """The branch a memory being written now should be scoped to.

    None for a detached HEAD or the default branch — there is nothing to
    reconcile later, and scoping every note written on main would penalise the
    whole store.
    """
    repo = repo_path(project, repository or "")
    if repo is None or not repo.exists():
        return None
    rc, name = _git(repo, "rev-parse", "--abbrev-ref", "HEAD")
    if rc != 0 or not name or name == "HEAD":
        return None
    return None if name == default_branch(repo) else name


def head_commit(project: str, repository: str | None) -> str | None:
    """Short HEAD of the memory's repo, for `source_commit` at write time.

    Without it staleness has nothing to measure from — which is why most
    agent-written memories in this store were never checkable.
    """
    repo = repo_path(project, repository or "")
    if repo is None or not repo.exists():
        return None
    rc, out = _git(repo, "rev-parse", "--short", "HEAD")
    return out or None if rc == 0 else None


@dataclass
class BranchStatus:
    item_id: str
    branch: str
    verdict: str
    reason: str


def classify(item: MemoryItem) -> BranchStatus:
    """Did this memory's branch land?"""
    branch = item.branch or ""
    repo = repo_path(item.project, item.repository or "")
    if repo is None or not repo.exists():
        return BranchStatus(item.id, branch, UNKNOWN,
                            "no checkout for this project/repository")

    base = default_branch(repo)
    branch_exists = _git(repo, "rev-parse", "--verify", "--quiet", branch)[0] == 0
    remote_exists = _git(
        repo, "rev-parse", "--verify", "--quiet", f"origin/{branch}")[0] == 0

    # Prefer the branch tip while it exists; fall back to the commit the memory
    # was written at, which survives the branch being deleted.
    tip = None
    if branch_exists:
        tip = _git(repo, "rev-parse", branch)[1] or None
    elif remote_exists:
        tip = _git(repo, "rev-parse", f"origin/{branch}")[1] or None
    elif item.source_commit:
        if _git(repo, "cat-file", "-e", f"{item.source_commit}^{{commit}}")[0] == 0:
            tip = item.source_commit
        else:
            # Branch gone AND its commit is unreachable: deleted without merging
            # (git eventually collects what nothing points at).
            return BranchStatus(item.id, branch, ABANDONED,
                                f"branch gone and {item.source_commit} is no "
                                f"longer a commit in this repo")

    if tip is None:
        return BranchStatus(item.id, branch, UNKNOWN,
                            "branch does not exist and the memory has no "
                            "source_commit to measure from")

    merged = _git(repo, "merge-base", "--is-ancestor", tip, base)[0] == 0
    if merged:
        return BranchStatus(item.id, branch, MERGED,
                            f"{tip[:9]} is an ancestor of {base}")
    if branch_exists or remote_exists:
        return BranchStatus(item.id, branch, OPEN,
                            f"branch still exists and is not merged into {base}")
    return BranchStatus(item.id, branch, ABANDONED,
                        f"branch gone and {tip[:9]} never reached {base}")


def scoped_items(
    project: str | None = None, store_dir: Path = STORE_DIR
) -> list[MemoryItem]:
    return [
        i for i in iter_items(store_dir, include_inbox=True)
        if i.branch and (not project or i.project == project)
    ]


def survey(
    project: str | None = None, store_dir: Path = STORE_DIR
) -> list[BranchStatus]:
    """Classify every branch-scoped memory. Read-only."""
    return [classify(i) for i in scoped_items(project, store_dir)]


def _rewrite(item: MemoryItem, store_dir: Path) -> Path:
    if item.store_path:
        path = Path(item.store_path)
        path.write_text(serialize_item(item), encoding="utf-8")
        return path
    return write_item(item, store_dir)


def reconcile(
    project: str | None = None,
    dry_run: bool = False,
    today: date | None = None,
    store_dir: Path = STORE_DIR,
) -> dict:
    """Promote merged memories, retire abandoned ones, leave the rest alone.

    Separate from `pm doctor` on purpose: doctor is read-only and has a test
    asserting it, so the command that reports and the command that changes the
    store stay distinguishable.
    """
    today = today or date.today()
    result: dict[str, list[dict]] = {MERGED: [], ABANDONED: [], OPEN: [], UNKNOWN: []}
    for item in scoped_items(project, store_dir):
        verdict = classify(item)
        entry = {"id": item.id, "branch": verdict.branch, "reason": verdict.reason}
        result[verdict.verdict].append(entry)
        if dry_run or verdict.verdict not in (MERGED, ABANDONED):
            continue

        if verdict.verdict == MERGED:
            repo = repo_path(item.project, item.repository or "")
            base_head = None
            if repo is not None and repo.exists():
                base_head = _git(repo, "rev-parse", "--short",
                                 default_branch(repo))[1] or None
            updated = item.model_copy(update={
                "branch": None,
                "source_commit": base_head or item.source_commit,
                "updated_at": today,
                "content": f"{item.content.rstrip()}\n\nMERGED "
                           f"{today.isoformat()}: branch {verdict.branch} landed; "
                           f"this is now true of the default branch.",
            })
            entry["reanchored_to"] = base_head
        else:
            # Kept, not deleted — a rejected approach is worth finding.
            updated = item.model_copy(update={
                "status": "outdated",
                "updated_at": today,
                "content": f"{item.content.rstrip()}\n\nABANDONED "
                           f"{today.isoformat()}: branch {verdict.branch} was "
                           f"dropped without merging. Kept for history; excluded "
                           f"from answers.",
            })
        _rewrite(updated, store_dir)
        entry["written"] = True
    return result
