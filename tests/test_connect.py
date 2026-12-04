"""Agent connect: the stdio bridge end to end over MCP, and writing agents' configs safely."""

import asyncio
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

from memoryd.clients import ClientRegistry
from memoryd.connect import SERVER_NAME, install


def test_bridge_forwards_every_tool_with_the_agents_token():
    from mcp.client.client import Client
    from mcp.client.stdio import StdioServerParameters

    from memoryd.demo import _free_port, _Stack

    home = Path(tempfile.mkdtemp(prefix="ml-bridge-"))
    token = ClientRegistry(home / "clients.json").mint("claude_desktop", "Claude Desktop")
    stack = _Stack(home, _free_port(), ingest_interval="0")
    stack.env["MEMORYLAYER_SEARCH"] = "keyword"
    try:
        stack.start()
        stack.control("POST", "/v1/ingest")
        params = StdioServerParameters(command=sys.executable, args=["-m", "memoryd", "bridge"],
                                       env={**os.environ, "MEMORYLAYER_AGENT_TOKEN": token, "MEMORYLAYER_URL": stack.mcp_url})

        async def run():
            async with Client(params) as c:
                names = sorted(t.name for t in (await c.list_tools()).tools)
                calls = {}
                for tool, args in [("my_access", {}), ("search_memory", {"query": "refunds runbook", "purpose": "meeting_recap"}),
                                   ("recent_activity", {"purpose": "meeting_recap", "time_range": "last_24h"}),
                                   ("request_access", {"purpose": "coding_help", "reason": "to debug the deploy"}),
                                   ("find_workflows", {"purpose": "workflow_mapping"})]:
                    r = await c.call_tool(tool, args)
                    data = getattr(r, "structured_content", None) or json.loads(r.content[0].text)
                    calls[tool] = data.get("result", data)
                return names, calls

        names, calls = asyncio.run(run())
        assert names == ["activity_summary", "find_workflows", "get_context", "get_workflow", "my_access", "recent_activity", "reconstruct_day", "request_access",
                                 "search_memory", "team_context"]
        assert calls["my_access"]["agent"] == "claude_desktop"
        assert calls["search_memory"]["decision"] == "allow" and "[EMAIL]" in json.dumps(calls["search_memory"])
        assert calls["recent_activity"]["items"]
        assert calls["request_access"]["decision"] == "consent_pending"
        assert calls["find_workflows"]["decision"] == "consent_pending"
        receipts = stack.control("GET", "/v1/receipts")["receipts"]
        assert {r["tool"] for r in receipts if r["client_id"] == "claude_desktop"} == {"my_access", "search_memory", "recent_activity", "request_access",
                                                                                          "find_workflows"}
    finally:
        stack.stop()
        shutil.rmtree(home, ignore_errors=True)


def test_bridge_without_memoryd_says_so_instead_of_failing():
    from memoryd.bridge import UNREACHABLE, build_bridge

    srv = build_bridge("http://127.0.0.1:9/mcp", "ml_x")
    from mcp.client.client import Client

    async def run():
        async with Client(srv) as c:
            r = await c.call_tool("my_access", {})
            return getattr(r, "structured_content", None) or json.loads(r.content[0].text)

    out = asyncio.run(run())
    assert out.get("result", out) == UNREACHABLE


def test_install_merges_into_existing_configs_with_a_backup(tmp_path):
    desktop = tmp_path / "claude_desktop_config.json"
    desktop.write_text(json.dumps({"mcpServers": {"other": {"command": "x"}}, "theme": "dark"}))
    msg = install("claude-desktop", "ml_secret", "127.0.0.1", 7341, desktop_config=desktop)
    data = json.loads(desktop.read_text())
    assert set(data["mcpServers"]) == {"other", SERVER_NAME} and data["theme"] == "dark"
    entry = data["mcpServers"][SERVER_NAME]
    assert entry["args"][-2:] == ["memoryd", "bridge"] and entry["env"]["MEMORYLAYER_AGENT_TOKEN"] == "ml_secret"
    assert "backup" in msg and len(list(tmp_path.glob("claude_desktop_config.json.bak-*"))) == 1

    cursor = tmp_path / "cursor" / "mcp.json"  # does not exist yet
    install("cursor", "ml_c", "127.0.0.1", 7341, cursor_config=cursor)
    assert json.loads(cursor.read_text())["mcpServers"][SERVER_NAME]["headers"]["Authorization"] == "Bearer ml_c"
    assert "Replaced" in install("cursor", "ml_c2", "127.0.0.1", 7341, cursor_config=cursor)
