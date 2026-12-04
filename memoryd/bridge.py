"""`memoryd bridge`: a local (stdio) MCP server that forwards to memoryd's HTTP endpoint with one agent's token.

For agents that launch MCP servers as local commands, such as Claude Desktop. The bridge holds no policy and no data:
every call goes to memoryd, which decides, minimises and writes the receipt exactly as for an HTTP agent.

Environment: MEMORYLAYER_AGENT_TOKEN (required, the agent's token from `memoryd connect`), MEMORYLAYER_URL (default
http://127.0.0.1:7341/mcp).
"""

from __future__ import annotations

import os

from mcp.server import MCPServer

from .tools.mcp import build_server, views

UNREACHABLE = {"decision": "error", "reason": "memoryd_unavailable",
               "message": "Memory Layer is not running on this computer. Ask the user to start it. Nothing was released."}


async def call_tool(url: str, token: str, tool: str, args: dict) -> dict:
    """One MCP tool call over Streamable HTTP with the agent's bearer token."""
    import json

    from mcp.client.client import Client
    from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client

    async with create_mcp_http_client(headers={"Authorization": f"Bearer {token}"}) as http:
        async with Client(streamable_http_client(url, http_client=http)) as client:
            res = await client.call_tool(tool, args)
            data = getattr(res, "structured_content", None) or getattr(res, "structuredContent", None)
            if data is None:
                data = json.loads(res.content[0].text)
            return data.get("result", data) if isinstance(data, dict) and set(data) == {"result"} else data


def build_bridge(url: str, token: str) -> MCPServer:
    """The agents' tool list (the same declarations memoryd serves every outside agent), each call forwarded."""

    async def forward(tool: str, args: dict, ctx=None) -> dict:
        try:
            return await call_tool(url, token, tool, {k: v for k, v in args.items() if v is not None})
        except Exception:
            return UNREACHABLE

    async def unlisted(tool: str, ctx=None) -> None:  # memoryd records the attempt, as for an HTTP agent
        try:
            await call_tool(url, token, tool, {})
        except Exception:
            pass

    return build_server(views()[0][0], forward, with_context=False, on_unlisted=unlisted)


def run_bridge() -> int:
    token = os.environ.get("MEMORYLAYER_AGENT_TOKEN", "").strip()
    if not token:
        import sys

        print("memoryd bridge: set MEMORYLAYER_AGENT_TOKEN to the agent's token (memoryd connect <agent>).", file=sys.stderr)
        return 2
    url = os.environ.get("MEMORYLAYER_URL", "http://127.0.0.1:7341/mcp")
    build_bridge(url, token).run("stdio")
    return 0
