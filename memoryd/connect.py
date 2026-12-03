"""Connecting agents: ready-to-paste MCP configs, and (opt-in) writing them into the agent's own settings.

HTTP agents (Claude Code, Cursor) talk to memoryd directly with their bearer token. Claude Desktop launches local
commands, so it runs `memoryd bridge` (stdio), which forwards to memoryd with the token.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import time
from pathlib import Path

from .config import REPO_ROOT

SERVER_NAME = "memory-layer"
CLAUDE_DESKTOP_CONFIG = Path("~/Library/Application Support/Claude/claude_desktop_config.json").expanduser()
CURSOR_CONFIG = Path("~/.cursor/mcp.json").expanduser()


def bridge_entry(token: str, url: str) -> dict:
    uv = shutil.which("uv") or "uv"  # apps launch commands with a short PATH, so use the absolute path
    return {"command": uv, "args": ["run", "--quiet", "--project", str(REPO_ROOT), "memoryd", "bridge"],
            "env": {"MEMORYLAYER_AGENT_TOKEN": token, "MEMORYLAYER_URL": url}}


def connect_snippets(token: str, host: str, port: int) -> dict:
    url = f"http://{host}:{port}/mcp"
    return {
        "claude_code": f'claude mcp add --transport http {SERVER_NAME} {url} --header "Authorization: Bearer {token}"',
        "cursor": {"mcpServers": {SERVER_NAME: {"url": url, "headers": {"Authorization": f"Bearer {token}"}}}},
        "claude_desktop": {"mcpServers": {SERVER_NAME: bridge_entry(token, url)}},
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
        "Claude Desktop (claude_desktop_config.json; runs memoryd bridge):",
        "  " + json.dumps(s["claude_desktop"]),
        "",
        "Or let memoryd write it: memoryd connect <agent> --install claude-code|cursor|claude-desktop",
    ])


def _merge_json(path: Path, entry: dict) -> str:
    """Add or replace our server in an mcpServers JSON file, after a timestamped backup. Returns a one-line summary."""
    data = {}
    backup = None
    if path.exists():
        text = path.read_text(encoding="utf-8")
        data = json.loads(text) if text.strip() else {}
        backup = path.with_name(f"{path.name}.bak-{time.strftime('%Y%m%d-%H%M%S')}")
        backup.write_text(text, encoding="utf-8")
    servers = data.setdefault("mcpServers", {})
    replaced = SERVER_NAME in servers
    servers[SERVER_NAME] = entry
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)
    return f"{'Replaced' if replaced else 'Added'} '{SERVER_NAME}' in {path}" + (f" (backup: {backup.name})" if backup else "")


def install(target: str, token: str, host: str, port: int, *, desktop_config: Path = CLAUDE_DESKTOP_CONFIG,
            cursor_config: Path = CURSOR_CONFIG, claude_cwd: Path = REPO_ROOT, claude_scope: str = "local") -> str:
    url = f"http://{host}:{port}/mcp"
    if target == "claude-desktop":
        return _merge_json(desktop_config, bridge_entry(token, url)) + ". Restart Claude Desktop."
    if target == "cursor":
        return _merge_json(cursor_config, {"url": url, "headers": {"Authorization": f"Bearer {token}"}}) + ". Restart Cursor."
    if target == "claude-code":
        claude = shutil.which("claude")
        if not claude:
            raise RuntimeError("the claude command is not installed")
        subprocess.run([claude, "mcp", "remove", SERVER_NAME, "-s", claude_scope], cwd=claude_cwd, capture_output=True)
        r = subprocess.run([claude, "mcp", "add", "--transport", "http", "-s", claude_scope, SERVER_NAME, url,
                            "--header", f"Authorization: Bearer {token}"], cwd=claude_cwd, capture_output=True, text=True)
        if r.returncode != 0:
            raise RuntimeError((r.stderr or r.stdout).strip().replace(token, "<token>"))
        where = f"for {claude_cwd}" if claude_scope == "local" else f"({claude_scope} scope)"
        return f"Added '{SERVER_NAME}' to Claude Code {where}."
    raise ValueError("target must be claude-code, cursor or claude-desktop")
