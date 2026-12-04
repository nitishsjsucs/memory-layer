"""`memoryd doctor`: checks that the gate is the only path from agents to captured data."""

from __future__ import annotations

import json
from pathlib import Path

import httpx

from .policy import PolicyError, load_policy

AGENT_CONFIGS = [
    Path("~/Library/Application Support/Claude/claude_desktop_config.json"),
    Path("~/.cursor/mcp.json"),
    Path("~/.claude.json"),
    Path("~/.codex/config.toml"),
]


def _mcp_entries(path: Path) -> list[tuple[str, str]]:
    """Return (name, flattened config) pairs for MCP servers found in an agent config file."""
    text = path.read_text(encoding="utf-8", errors="replace")
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return [("(raw)", text)]
    found: list[tuple[str, str]] = []

    def walk(node):
        if isinstance(node, dict):
            for k, v in node.items():
                if k in ("mcpServers", "mcp_servers") and isinstance(v, dict):
                    found.extend((name, json.dumps(cfg)) for name, cfg in v.items())
                else:
                    walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)

    walk(data)
    return found


def run_doctor(s) -> int:
    problems = 0

    def ok(msg):
        print(f"  ok    {msg}")

    def bad(msg):
        nonlocal problems
        problems += 1
        print(f"  FAIL  {msg}")

    print("Capture service")
    try:
        httpx.get(f"{s.capture_url}/health", timeout=3).raise_for_status()
        ok(f"reachable at {s.capture_url}")
    except httpx.HTTPError as e:
        bad(f"not reachable at {s.capture_url} ({e.__class__.__name__}); start it, or run `memoryd fixture-capture` for development")
    if not s.capture_key:
        bad("no capture API key: run capture/run.sh (it writes ~/.memorylayer/capture.key) or set MEMORYLAYER_CAPTURE_KEY")
    else:
        try:
            r = httpx.get(f"{s.capture_url}/search", params={"limit": 1}, timeout=3)
            if r.status_code in (401, 403):
                ok("capture API rejects requests without a key")
            else:
                bad("capture API answered a request WITHOUT a key; turn its API auth on")
        except httpx.HTTPError:
            pass

    print("Policy")
    try:
        p = load_policy(s.policy_path)
        ok(f"{s.policy_path} v{p.version}: {sum(len(g) for g in p.grants.values())} grants, default deny")
    except (OSError, PolicyError) as e:
        bad(f"{e}" if str(s.policy_path) in str(e) else f"{s.policy_path}: {e}")
        print("        memoryd serve starts locked with this file (a running one locks when the file changes to this): nothing\n"
              "        is shared with agents, nothing new is stored and Memory Layer's agents do not start until it is fixed.")

    print("Memory index and ledger")
    if s.index_path.exists():
        from .index import MemoryIndex

        st = MemoryIndex(s.index_path).stats()
        ok(f"{s.index_path}: {st['moments']} moments, last ingest {st['last_ingest'] or 'never'}")
    else:
        ok(f"{s.index_path} not created yet (memoryd serve or memoryd ingest creates it)")
    if s.ledger_path.exists():
        from .ledger import Ledger

        v = Ledger(s.ledger_path).receipts.verify()
        if v.ok:
            ok(f"receipt chain verified ({v.count} receipts)")
        else:
            bad(f"receipt chain broken at #{v.first_bad_seq}: {v.detail}")
    else:
        ok(f"{s.ledger_path} not created yet")
    if s.retrieval != "index":
        print(f"  note  MEMORYLAYER_RETRIEVAL={s.retrieval}: running the Phase 0 post-filter baseline")

    print("Agent configs (no agent may reach the capture service directly)")
    port = s.capture_url.rsplit(":", 1)[-1].strip("/")
    for raw in AGENT_CONFIGS:
        path = raw.expanduser()
        if not path.exists():
            continue
        direct = [name for name, cfg in _mcp_entries(path) if f":{port}" in cfg or (s.capture_key and s.capture_key in cfg)]
        for name in direct:
            bad(f"{path}: MCP server '{name}' points at the capture service; remove it so the gate is the only path")
        if not direct:
            ok(f"{path}: no direct capture entries")
    print("\nAll checks passed." if problems == 0 else f"\n{problems} problem(s) found.")
    return 0 if problems == 0 else 1
