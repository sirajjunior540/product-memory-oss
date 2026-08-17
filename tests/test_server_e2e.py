"""E2E: drive the real MCP server over stdio with the real MCP client —
spawned process, real handshake, real tool calls against the seeded demo store."""

import json
import sys

import anyio
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from product_memory.config import PACKAGE_ROOT

SERVER = StdioServerParameters(
    command=sys.executable,
    args=["-m", "product_memory.server"],
    cwd=str(PACKAGE_ROOT),
)

EXPECTED_TOOLS = {
    "get_project_overview", "get_task_context", "search_product_memory",
    "get_domain_rules", "get_related_decisions", "why_code",
    "get_recent_work", "propose_memory",
}


async def _session_checks():
    async with stdio_client(SERVER) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()

            tools = await session.list_tools()
            assert EXPECTED_TOOLS <= {t.name for t in tools.tools}

            result = await session.call_tool(
                "get_task_context",
                {"task": "why is dispatch batched per tenant", "project": "beacon"},
            )
            assert not result.isError
            packet = json.loads(result.content[0].text)
            assert packet["task_understanding"] == "why is dispatch batched per tenant"
            assert any(
                "tenant" in s["statement"].lower() for s in packet["architecture"]
            )

            result = await session.call_tool(
                "why_code",
                {"file": "beacon/dispatch/scheduler.py"},
            )
            assert not result.isError
            card = json.loads(result.content[0].text)
            assert card["symbol"] == "next_batch_for_tenant"

            result = await session.call_tool("get_recent_work", {"project": "beacon"})
            assert not result.isError


def test_server_e2e_stdio():
    anyio.run(_session_checks)
