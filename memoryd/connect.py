"""Ready-to-paste MCP configs for an agent's token (used by `memoryd connect` and the console's Connect dialog)."""

from __future__ import annotations

import json


def connect_snippets(token: str, host: str, port: int) -> dict:
    url = f"http://{host}:{port}/mcp"
    return {
        "claude_code": f'claude mcp add --transport http memory-layer {url} --header "Authorization: Bearer {token}"',
        "cursor": {"mcpServers": {"memory-layer": {"url": url, "headers": {"Authorization": f"Bearer {token}"}}}},
        "claude_desktop": {"mcpServers": {"memory-layer": {"command": "uvx", "args": ["mcp-proxy", "--transport", "streamablehttp", url],
                                                           "env": {"API_ACCESS_TOKEN": token}}}},
    }


def connect_text(client_id: str, token: str, host: str, port: int) -> str:
    s = connect_snippets(token, host, port)
    return "\n".join([
        f"Connected agent '{client_id}'. This token is shown once; only its hash is stored.",
        "",
        "Claude Code:",
        "  " + s["claude_code"],
        "",
        "Cursor (~/.cursor/mcp.json):",
        "  " + json.dumps(s["cursor"]),
        "",
        "Claude Desktop (claude_desktop_config.json, via the mcp-proxy stdio bridge; not yet tested):",
        "  " + json.dumps(s["claude_desktop"]),
    ])
