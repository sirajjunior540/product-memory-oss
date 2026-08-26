"""Installing the agent instruction block — the layer the MCP registration misses.

Registering the server makes the tools available. It does not make an agent use
them, and the two places that could carry that rule are not equally strong:

  * `server.py`'s INSTRUCTIONS string ships with the connection and is read once
    when the server connects. It is advisory, and easy to drift past — this
    project's own author watched an agent skip "call why_code before rewriting an
    existing function" for a whole session with that text already in context.
  * `~/.claude/CLAUDE.md` is re-injected every session. It is the layer that
    actually holds.

So INSTRUCTION_BLOCK.md is the single source of truth, and this module installs
it into the strong layer instead of leaving it as a copy-paste step in a README
that a new installer may never read.

The file being written belongs to the user, is edited by hand, and lives outside
this repo. Everything here follows from that:
  * the existing `## Product memory` section is REPLACED, never stacked, so
    re-running cannot leave two conflicting copies of the rules;
  * every other section is preserved byte for byte;
  * an already-current file is not rewritten at all, so `pm wire` is safe to put
    in a setup script that runs repeatedly;
  * a differing section is backed up before it is replaced, and the caller has
    to say yes;
  * the write is atomic (temp file + replace), because a half-written CLAUDE.md
    is worse than an out-of-date one.
"""

from __future__ import annotations

import os
import re
from datetime import datetime
from pathlib import Path

from .config import PACKAGE_ROOT

BLOCK_FILE = PACKAGE_ROOT / "INSTRUCTION_BLOCK.md"
DEFAULT_TARGET = Path.home() / ".claude" / "CLAUDE.md"

# The heading that marks our section. Matched loosely on the parenthetical so a
# user who renamed the server in their own copy still gets an update rather than
# a second section appended below the first.
_HEADING_RE = re.compile(r"^##\s+Product memory\b.*$", re.MULTILINE)
_NEXT_HEADING_RE = re.compile(r"^#{1,2}\s+\S", re.MULTILINE)

# The OSS copy of INSTRUCTION_BLOCK.md ships the project list as a placeholder
# for the installer to fill in. Two clones of this project (say a public one and
# a private one) therefore hold two different blocks aiming at the SAME default
# target, and running `pm wire` from the wrong clone would replace a real,
# filled-in project list with the placeholder. Detected and refused — see
# PlaceholderWouldOverwrite.
PLACEHOLDER_MARKERS = ("<list your projects here",)


def placeholder_in(block: str) -> str | None:
    """The unfilled placeholder in this block, if any."""
    for marker in PLACEHOLDER_MARKERS:
        if marker in block:
            return marker
    return None


class PlaceholderWouldOverwrite(Exception):
    """Refusing to replace a filled-in section with an unedited template.

    Raised rather than warned, because the thing at risk is the one part of the
    block a person had to write themselves.
    """

    def __init__(self, marker: str, block_file: Path, target: Path):
        self.marker = marker
        self.block_file = block_file
        self.target = target
        super().__init__(
            f"{block_file} still contains the placeholder {marker!r}, and "
            f"{target} already has a filled-in section. Edit the block first, "
            f"or point --target somewhere else."
        )


def canonical_block(block_file: Path = BLOCK_FILE) -> str:
    """The block to install: everything after the first `---` fence.

    INSTRUCTION_BLOCK.md opens with a note explaining what the file is for; only
    the part below the fence is meant for an agent's context.
    """
    raw = block_file.read_text(encoding="utf-8")
    _, sep, body = raw.partition("\n---\n")
    if not sep:
        raise ValueError(
            f"{block_file}: expected a '---' fence separating the explanation "
            f"from the block to install"
        )
    body = body.strip()
    if not _HEADING_RE.search(body):
        raise ValueError(f"{block_file}: block below the fence has no '## Product memory' heading")
    return body


def find_section(text: str) -> tuple[int, int] | None:
    """(start, end) of the existing Product memory section, or None.

    The section runs to the next top- or second-level heading, so a user's own
    sections after ours survive untouched.
    """
    match = _HEADING_RE.search(text)
    if not match:
        return None
    following = _NEXT_HEADING_RE.search(text, match.end())
    return match.start(), following.start() if following else len(text)


def plan(target: Path = DEFAULT_TARGET, block_file: Path = BLOCK_FILE) -> dict:
    """What `apply` would do, without doing it.

    status is one of: create (no such file), append (file exists, no section),
    current (section already matches — nothing to write), update (section
    differs).
    """
    block = canonical_block(block_file)
    marker = placeholder_in(block)
    base = {"target": target, "block": block, "placeholder": marker}
    if not target.exists():
        return {**base, "status": "create", "existing": None}
    text = target.read_text(encoding="utf-8")
    span = find_section(text)
    if span is None:
        return {**base, "status": "append", "existing": None}
    existing = text[span[0]:span[1]].strip()
    status = "current" if existing == block else "update"
    return {**base, "status": status, "existing": existing}


def _atomic_write(target: Path, text: str) -> None:
    tmp = target.with_name(target.name + ".pm-tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, target)


def apply(
    target: Path = DEFAULT_TARGET,
    block_file: Path = BLOCK_FILE,
    backup: bool = True,
) -> dict:
    """Install the block. Returns the plan, plus `wrote` and any `backup` path.

    Callers are expected to have confirmed with the user when the plan says
    `update` — this function does not prompt, so it stays usable from a script.
    """
    result = plan(target, block_file)
    block = result["block"]
    if result["status"] == "current":
        return {**result, "wrote": False, "backup": None}
    # A fresh install with a placeholder is fine — better than no rules at all,
    # and the README says to edit it. Overwriting someone's filled-in list with
    # one is not.
    if (
        result["status"] == "update"
        and result["placeholder"]
        and not placeholder_in(result["existing"] or "")
    ):
        raise PlaceholderWouldOverwrite(result["placeholder"], block_file, target)

    if result["status"] == "create":
        target.parent.mkdir(parents=True, exist_ok=True)
        new_text = block + "\n"
    else:
        text = target.read_text(encoding="utf-8")
        span = find_section(text)
        if span is None:
            # Appended with a blank line before it, and the file's own trailing
            # content left alone.
            new_text = text.rstrip("\n") + "\n\n" + block + "\n"
        else:
            head, tail = text[:span[0]], text[span[1]:]
            new_text = head + block + ("\n\n" + tail.lstrip("\n") if tail.strip() else "\n")

    # Only a replacement can lose something. Backing up an append would leave a
    # trail of .bak files next to a file nothing was taken from, and the
    # "previous version kept at ..." line would be telling the user about a
    # rescue that was never needed.
    backup_path = None
    if backup and result["status"] == "update":
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        backup_path = target.with_name(f"{target.name}.bak-{stamp}")
        backup_path.write_text(target.read_text(encoding="utf-8"), encoding="utf-8")

    _atomic_write(target, new_text)
    return {**result, "wrote": True, "backup": backup_path}
