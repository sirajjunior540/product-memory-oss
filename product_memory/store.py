"""Canonical store: markdown files with YAML frontmatter under memory-store/.

Layout: memory-store/<project>/<repository>/<id>.md, plus memory-store/_inbox/
for agent-proposed items awaiting human promotion.

The store is the source of truth; index.sqlite is disposable and rebuilt from
these files. Git provides history, review (PR = verification), and blame.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import yaml

from .config import INBOX_DIR, STORE_DIR
from .models import MemoryItem

FRONTMATTER_DELIM = "---"


def parse_item(path: Path) -> MemoryItem:
    """Parse one store file into a MemoryItem."""
    raw = path.read_text(encoding="utf-8")
    if not raw.startswith(FRONTMATTER_DELIM):
        raise ValueError(f"{path}: missing frontmatter")
    _, fm, body = raw.split(FRONTMATTER_DELIM, 2)
    meta = yaml.safe_load(fm)
    return MemoryItem(**meta, content=body.strip(), store_path=str(path))


def iter_items(store_dir: Path = STORE_DIR, include_inbox: bool = False) -> Iterator[MemoryItem]:
    """Yield every item in the store (skipping _inbox unless asked)."""
    inbox = store_dir / "_inbox"
    for path in sorted(store_dir.rglob("*.md")):
        if path.name == "README.md":
            continue
        if not include_inbox and inbox in path.parents:
            continue
        yield parse_item(path)


def serialize_item(item: MemoryItem) -> str:
    """Render a MemoryItem back to frontmatter + body markdown."""
    meta = item.model_dump(
        mode="json", exclude_none=True, exclude={"content", "store_path"}
    )
    if not meta.get("tags"):
        meta.pop("tags", None)
    fm = yaml.safe_dump(meta, sort_keys=False, allow_unicode=True, width=100)
    return f"---\n{fm}---\n{item.content.strip()}\n"


def _target_path(item: MemoryItem, store_dir: Path = STORE_DIR) -> Path:
    """Where this item belongs. The one definition of canonical placement."""
    return store_dir / item.project / (item.repository or "_project") / f"{item.id}.md"


def _free_id(memory_id: str, store_dir: Path = STORE_DIR) -> str:
    """`id`, or `id-2`/`id-3`/... — the first not already used anywhere.

    Scans the whole tree, not one directory: an id has to be unique across the
    store because that is what the index keys on.
    """
    suffix = 2
    while any(store_dir.rglob(f"{memory_id}-{suffix}.md")):
        suffix += 1
    return f"{memory_id}-{suffix}"


def write_item(item: MemoryItem, store_dir: Path = STORE_DIR) -> Path:
    """Write an item to its canonical location memory-store/<project>/<repo>/.
    Idempotent: same id -> same path, overwritten (importers re-run safely)."""
    path = _target_path(item, store_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(serialize_item(item), encoding="utf-8")
    return path


def write_proposed(item: MemoryItem, inbox_dir: Path = INBOX_DIR) -> Path:
    """Write an agent-proposed item into _inbox/ with status forced to
    'proposed'. Agents can NEVER write 'verified' — promotion is a human git
    action (`pm review`), never an agent one.

    Collision-safe: an existing id gets a -2, -3, ... suffix rather than
    overwriting, so a proposal can never silently replace a pending one.
    """
    inbox_dir.mkdir(parents=True, exist_ok=True)
    item = item.model_copy(update={"status": "proposed"})
    # Exclusive create rather than exists()-then-write: the check-then-act
    # version let two concurrent proposals pick the same path, and one
    # silently overwrote the other — the exact thing this function promises
    # cannot happen.
    suffix = 1
    while True:
        name = item.id if suffix == 1 else f"{item.id}-{suffix}"
        path = inbox_dir / f"{name}.md"
        try:
            with path.open("x", encoding="utf-8") as fh:
                fh.write(serialize_item(item.model_copy(update={"id": name})))
            return path
        except FileExistsError:
            suffix += 1


class HumanVerifiedCollision(Exception):
    """An auto-approved write would have replaced a human-verified memory.

    Raised rather than overwritten, and rather than silently suffixed: the two
    notes claim the same id, so one of them is wrong, and which one is a
    question only the person who verified the first can answer.
    """

    def __init__(self, memory_id: str, path):
        self.memory_id = memory_id
        self.path = path
        super().__init__(
            f"{memory_id} is already verified by a human ({path}); "
            f"queued for review instead of overwriting it"
        )


def write_verified(item: MemoryItem, verified_by: str, store_dir: Path = STORE_DIR) -> Path:
    """Write straight into the canonical tree, skipping the inbox.

    The auto-approve path (`PM_REVIEW=1` turns it off and restores the inbox).
    The owner asked for this default: a proposal that sits unreviewed is a fact
    the next session does not have, and in practice the review queue was the
    thing standing between writing a memory and being able to use it.

    What auto-approve does NOT relax, because these are the parts that protect
    the store rather than gate it:
      * secret redaction still runs before the write — the store is committed
        to git, and an approved secret is worse than a queued one;
      * a memory a HUMAN verified is never silently replaced. `write_item`
        overwrites by id — which is right for an update, and wrong when the
        thing being overwritten is a fact a person checked and a machine now
        disagrees with. Those go to the inbox instead, which is the one case
        where auto-approve still asks. Re-writing a machine-approved entry, or
        a brand new id, overwrites as normal.

    `verified_by` records that a machine approved this, not a person. That
    distinction is why the field exists and why it is not left blank: a reader
    deciding how much to trust a note can tell the two apart, and `pm review`
    can still be pointed at machine-approved entries later.
    """
    existing = store_dir / f"{item.id}.md"
    if not existing.exists():
        for candidate in store_dir.rglob(f"{item.id}.md"):
            existing = candidate
            break
    if existing.exists():
        prior = parse_item(existing)
        if prior.status == "verified" and (prior.verified_by or "") != "auto":
            raise HumanVerifiedCollision(item.id, existing)
        # Same id, different home. `write_item` places by
        # <project>/<repository>/<id>.md, so when this item's repository (or
        # project) differs from where the id already lives, writing it would
        # leave TWO files claiming one id — and `index.build` then refuses the
        # whole rebuild, reporting one of them as unreachable. It happened for
        # real, in the author's private store: three notes were written once
        # under repository 'checkout' and again under 'acme/checkout', and
        # `pm index` failed from then on.
        #
        # Suffixed rather than overwritten, because the two notes are about the
        # same symbol but are not the same note — which of them is right, or
        # whether they should be merged, is not a machine's call. Suffixed
        # rather than refused, because losing a memory to protect an id is the
        # worse trade. Same convention as `write_proposed`.
        if existing.resolve() != _target_path(item, store_dir).resolve():
            item = item.model_copy(update={"id": _free_id(item.id, store_dir)})

    item = item.model_copy(update={"status": "verified", "verified_by": verified_by})
    return write_item(item, store_dir)


def promote(path: Path, verified_by: str, store_dir: Path = STORE_DIR) -> Path:
    """Human promotion: flip an inbox item to verified and move it into the
    canonical tree. Called only from `pm review`, never from an MCP tool."""
    item = parse_item(path)
    item = item.model_copy(
        update={"status": "verified", "verified_by": verified_by}
    )
    new_path = write_item(item, store_dir)
    path.unlink()
    return new_path
