"""`pm wire` tests.

The file being written is the user's own, hand-edited, and outside this repo, so
these tests are mostly about what must NOT happen to it: no stacked duplicate
sections, no lost neighbouring sections, no rewrite when nothing changed.
"""

from pathlib import Path

import pytest

from product_memory import instructions

BLOCK = """# Canonical agent instruction block

Explanation the agent never needs to read.

---

## Product memory (MCP server: `product-memory`)

Call get_task_context before planning.
"""


@pytest.fixture
def block_file(tmp_path: Path) -> Path:
    p = tmp_path / "INSTRUCTION_BLOCK.md"
    p.write_text(BLOCK)
    return p


def test_only_the_part_below_the_fence_is_installed(block_file):
    block = instructions.canonical_block(block_file)
    assert block.startswith("## Product memory")
    assert "Explanation the agent never needs" not in block


def test_a_block_file_without_a_fence_is_rejected(tmp_path: Path):
    bad = tmp_path / "INSTRUCTION_BLOCK.md"
    bad.write_text("## Product memory\n\nno fence above me\n")
    with pytest.raises(ValueError, match="fence"):
        instructions.canonical_block(bad)


def test_creates_the_file_when_absent(tmp_path: Path, block_file):
    target = tmp_path / "nested" / "CLAUDE.md"
    res = instructions.apply(target, block_file)
    assert res["status"] == "create" and res["wrote"]
    assert target.read_text().startswith("## Product memory")
    assert res["backup"] is None


def test_appends_without_disturbing_existing_content(tmp_path: Path, block_file):
    target = tmp_path / "CLAUDE.md"
    target.write_text("## My own rules\n\nAlways run the tests.\n")
    res = instructions.apply(target, block_file)
    text = target.read_text()
    assert "## My own rules" in text and "Always run the tests." in text
    assert text.index("## My own rules") < text.index("## Product memory")
    # nothing was replaced, so nothing needed rescuing
    assert res["backup"] is None
    assert not list(tmp_path.glob("*.bak-*"))


def test_rerunning_writes_nothing(tmp_path: Path, block_file):
    """`pm wire` goes in setup scripts that run repeatedly."""
    target = tmp_path / "CLAUDE.md"
    instructions.apply(target, block_file)
    mtime = target.stat().st_mtime_ns
    second = instructions.apply(target, block_file)
    assert second["status"] == "current" and not second["wrote"]
    assert target.stat().st_mtime_ns == mtime
    assert target.read_text().count("## Product memory") == 1


def test_an_outdated_section_is_replaced_never_stacked(tmp_path: Path, block_file):
    target = tmp_path / "CLAUDE.md"
    target.write_text(
        "## Product memory (MCP server: `product-memory`)\n\nOld and wrong.\n"
    )
    res = instructions.apply(target, block_file)
    text = target.read_text()
    assert res["status"] == "update"
    assert text.count("## Product memory") == 1
    assert "Old and wrong." not in text
    assert res["backup"].read_text().count("Old and wrong.") == 1


def test_sections_on_both_sides_survive_a_replacement(tmp_path: Path, block_file):
    target = tmp_path / "CLAUDE.md"
    target.write_text(
        "# Top\n\nPreamble.\n\n"
        "## Product memory (MCP server: `product-memory`)\n\nOld.\n\n"
        "## Something after\n\nKeep me exactly.\n"
    )
    instructions.apply(target, block_file)
    text = target.read_text()
    assert "Preamble." in text
    assert "## Something after\n\nKeep me exactly." in text
    assert "Old." not in text
    assert text.count("## Product memory") == 1


def test_a_renamed_heading_still_updates_rather_than_duplicating(tmp_path: Path, block_file):
    """Loose heading match: someone who retitled the section gets an update,
    not a second copy of the rules contradicting their own."""
    target = tmp_path / "CLAUDE.md"
    target.write_text("## Product memory server (mine)\n\nOld.\n")
    instructions.apply(target, block_file)
    assert target.read_text().count("Product memory") == 1


def test_plan_never_writes(tmp_path: Path, block_file):
    target = tmp_path / "CLAUDE.md"
    target.write_text("## Product memory\n\nOld.\n")
    before = target.read_text()
    assert instructions.plan(target, block_file)["status"] == "update"
    assert target.read_text() == before


PLACEHOLDER_BLOCK = BLOCK.replace(
    "Call get_task_context before planning.",
    "Projects: <list your projects here — the ids you use in projects.yaml>.",
)


def test_a_template_block_cannot_overwrite_a_filled_in_section(tmp_path: Path):
    """Two clones of this project (public + private) hold two different blocks
    aiming at the same default target. Running wire from the wrong one must not
    replace a real project list with the placeholder."""
    block_file = tmp_path / "INSTRUCTION_BLOCK.md"
    block_file.write_text(PLACEHOLDER_BLOCK)
    target = tmp_path / "CLAUDE.md"
    target.write_text("## Product memory\n\nProjects: orbitcart, beacon.\n")

    with pytest.raises(instructions.PlaceholderWouldOverwrite, match="placeholder"):
        instructions.apply(target, block_file)
    assert "orbitcart, beacon" in target.read_text()


def test_a_template_block_may_still_create_a_fresh_file(tmp_path: Path):
    """A fresh install with the placeholder beats no rules at all."""
    block_file = tmp_path / "INSTRUCTION_BLOCK.md"
    block_file.write_text(PLACEHOLDER_BLOCK)
    target = tmp_path / "CLAUDE.md"
    res = instructions.apply(target, block_file)
    assert res["wrote"] and res["placeholder"]
    assert "<list your projects here" in target.read_text()
