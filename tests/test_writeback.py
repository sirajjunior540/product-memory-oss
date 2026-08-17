"""Write-back tests: agents may only ever create 'proposed' items, secrets
never reach the store, and promotion is a human-only path."""

import json
import os
import sys

import anyio
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from product_memory.config import PACKAGE_ROOT
from product_memory.models import MemoryItem
from product_memory.store import parse_item, promote, write_proposed

SERVER = StdioServerParameters(
    command=sys.executable,
    args=["-m", "product_memory.server"],
    cwd=str(PACKAGE_ROOT),
)


def _server_with(**env):
    """The server, launched with extra environment.

    `monkeypatch.setenv` cannot reach it — `stdio_client` spawns a subprocess,
    so a variable set in the test process is simply not there. Anything that
    changes server behaviour has to be passed on the parameters like this, or
    the test silently exercises the default and passes for the wrong reason.
    """
    return StdioServerParameters(
        command=sys.executable,
        args=["-m", "product_memory.server"],
        cwd=str(PACKAGE_ROOT),
        env={**os.environ, **env},
    )


def _item(**over) -> MemoryItem:
    base = dict(
        id="test-item", project="beacon", repository="beacon",
        type="code_symbol", title="t", status="verified", content="WHAT: x",
    )
    return MemoryItem(**{**base, **over})


def test_status_forced_to_proposed(tmp_path):
    path = write_proposed(_item(status="verified"), inbox_dir=tmp_path)
    assert parse_item(path).status == "proposed"


def test_collision_never_overwrites(tmp_path):
    first = write_proposed(_item(content="WHAT: first"), inbox_dir=tmp_path)
    second = write_proposed(_item(content="WHAT: second"), inbox_dir=tmp_path)
    assert first != second
    assert parse_item(first).content == "WHAT: first"
    assert parse_item(second).id == "test-item-2"


def test_promote_is_human_path(tmp_path):
    inbox, store = tmp_path / "_inbox", tmp_path / "store"
    path = write_proposed(_item(), inbox_dir=inbox)
    new_path = promote(path, verified_by="demo-reviewer", store_dir=store)
    promoted = parse_item(new_path)
    assert promoted.status == "verified" and promoted.verified_by == "demo-reviewer"
    assert not path.exists(), "inbox copy must be consumed"


async def _propose_via_mcp(server=None):
    async with stdio_client(server or SERVER) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            result = await session.call_tool("propose_memory", {
                "title": "E2E test proposal — safe to delete",
                "content": "WHAT: test\nWHY: verifying write-back\n"
                           "password: Fake-Demo-Secret-71QZ!",
                "type": "code_symbol",
                "project": "beacon",
                "repository": "beacon",
                "file": "tests/fake.py",
                "symbol": "fake_fn",
            })
            assert not result.isError
            return json.loads(result.content[0].text)


def test_propose_via_mcp_redacts_and_auto_approves():
    """The default: written straight to the canonical tree, redacted.

    Auto-approve is deliberate — a proposal sitting in the inbox is a fact the
    next session does not have. What it must NOT relax is redaction: the store
    is committed to git, so an approved secret is worse than a queued one, and
    that is asserted here rather than assumed.
    """
    payload = anyio.run(_propose_via_mcp)
    try:
        assert payload["status"] == "verified"
        assert payload["verified_by"] == "auto", "a machine approved this, say so"
        assert payload["redactions"] >= 1, "credential should have been redacted"
        item = parse_item(__import__("pathlib").Path(payload["path"]))
        assert item.status == "verified"
        assert "Fake-Demo-Secret" not in item.content
        assert "_inbox" not in payload["path"], "auto-approved entries are live"
    finally:
        __import__("pathlib").Path(payload["path"]).unlink(missing_ok=True)


def test_review_mode_still_quarantines():
    """`PM_REVIEW=1` restores the old behaviour, which is the escape hatch the
    default depends on being real — so it is tested, not just documented."""
    payload = anyio.run(_propose_via_mcp, _server_with(PM_REVIEW="1"))
    try:
        assert payload["status"] == "proposed"
        assert "_inbox" in payload["path"], "review mode must quarantine"
        assert payload["redactions"] >= 1
    finally:
        __import__("pathlib").Path(payload["path"]).unlink(missing_ok=True)


def test_invalid_type_rejected_not_written():
    async def call():
        async with stdio_client(SERVER) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                result = await session.call_tool("propose_memory", {
                    "title": "bad", "content": "x", "type": "essay",
                    "project": "beacon",
                })
                return json.loads(result.content[0].text)

    payload = anyio.run(call)
    assert payload["status"] == "rejected"
