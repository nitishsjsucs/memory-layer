"""`memoryd bridge`: a local (stdio) MCP server that forwards to memoryd's HTTP endpoint with one agent's token.

For agents that launch MCP servers as local commands, such as Claude Desktop. The bridge holds no policy and no data:
every call goes to memoryd, which decides, minimises and writes the receipt exactly as for an HTTP agent.

Environment: MEMORYLAYER_AGENT_TOKEN (required, the agent's token from `memoryd connect`), MEMORYLAYER_URL (default
http://127.0.0.1:7341/mcp).
"""

from __future__ import annotations

import os
from typing import Annotated

from mcp.server import MCPServer
from mcp.types import ToolAnnotations
from pydantic import Field

from . import __version__
from .server import INSTRUCTIONS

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
    mcp = MCPServer(name="memory-layer", version=__version__, instructions=INSTRUCTIONS)
    read_only = ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False)

    async def forward(tool: str, args: dict) -> dict:
        try:
            return await call_tool(url, token, tool, {k: v for k, v in args.items() if v is not None})
        except Exception:
            return UNREACHABLE

    @mcp.tool(annotations=read_only)
    async def search_memory(
        query: Annotated[str, Field(description="What to look for, in plain words or keywords.")],
        purpose: Annotated[str, Field(description="Why you need it, e.g. coding_help or meeting_recap. Must be a purpose you hold or can request.")],
        time_range: Annotated[str | None, Field(description="Optional: last_hour, today, last_24h or last_7d. Never widens your access.")] = None,
        limit: Annotated[int | None, Field(description="Optional maximum number of snippets (your grant may allow fewer).", ge=1, le=20)] = None,
    ) -> dict:
        """Search the user's memory for one declared purpose. Returns minimised, masked snippets, consent_pending, or a reasoned denial."""
        return await forward("search_memory", {"query": query, "purpose": purpose, "time_range": time_range, "limit": limit})

    @mcp.tool(annotations=read_only)
    async def recent_activity(
        purpose: Annotated[str, Field(description="Why you need it, e.g. coding_help or meeting_recap.")],
        time_range: Annotated[str | None, Field(description="last_hour (default), today, last_24h or last_7d. Never widens your access.")] = "last_hour",
        limit: Annotated[int | None, Field(description="Optional maximum number of snippets (your grant may allow fewer).", ge=1, le=20)] = None,
    ) -> dict:
        """The user's most recent moments for one purpose, oldest first: use it for "what was I just doing" or "what was just said"."""
        return await forward("recent_activity", {"purpose": purpose, "time_range": time_range, "limit": limit})

    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=False))
    async def request_access(
        purpose: Annotated[str, Field(description="The purpose you need, from my_access's can_request list.")],
        reason: Annotated[str | None, Field(description="One short sentence for the user on why you need it (shown to them as your words).", max_length=200)] = None,
    ) -> dict:
        """Ask the user for access to a purpose before searching. They decide in Memory Layer, outside this chat; then call search_memory."""
        return await forward("request_access", {"purpose": purpose, "reason": reason})

    @mcp.tool(annotations=read_only)
    async def my_access() -> dict:
        """List the purposes this agent holds (standing or temporary), what each allows, and which purposes it can request."""
        return await forward("my_access", {})

    return mcp


def run_bridge() -> int:
    token = os.environ.get("MEMORYLAYER_AGENT_TOKEN", "").strip()
    if not token:
        import sys

        print("memoryd bridge: set MEMORYLAYER_AGENT_TOKEN to the agent's token (memoryd connect <agent>).", file=sys.stderr)
        return 2
    url = os.environ.get("MEMORYLAYER_URL", "http://127.0.0.1:7341/mcp")
    build_bridge(url, token).run("stdio")
    return 0
