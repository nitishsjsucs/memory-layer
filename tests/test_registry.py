"""The tool registry is the one list of MCP tools: memoryd's server (per caller), the stdio bridge, replay and the sandbox
all expose exactly what it declares for their audience, every tool declares both label forms, and every valid call by a
client allowed to make it leaves exactly one receipt."""

import asyncio
import json

import pytest
from starlette.testclient import TestClient

from memoryd.bridge import build_bridge
from memoryd.server import build_app
from memoryd.tools import REGISTRY, describe_call, dispatch, scrub_label
from memoryd.tools.registry import Arg, Label, Tool
from memoryd.workflows.agents import call_tool, client_id
from memoryd.workflows.workspace import TASKS

from .test_workflows import make_rt

H = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json", "mcp-protocol-version": "2025-06-18"}
PUBLIC = [t.name for t in REGISTRY if t.callers is None]
INTERNAL = [t.name for t in REGISTRY if t.callers is not None]
REVIEW = [t for t in INTERNAL if REGISTRY.tools[t].callable_by("workflow_review")]  # what a workflow agent sees besides PUBLIC


@pytest.fixture
def rt(tmp_path, monkeypatch):
    monkeypatch.delenv("MEMORYLAYER_POLICY", raising=False)
    return make_rt(tmp_path)


def rpc(c, token, method, params=None, id=1):
    h = {**H, **({"Authorization": f"Bearer {token}"} if token else {})}
    r = c.post("/mcp", headers=h, json={"jsonrpc": "2.0", "id": id, "method": method, "params": params or {}})
    assert r.status_code == 200, r.text
    return r.json()["result"]


def test_the_registry_splits_agents_tools_from_internal_ones():
    assert PUBLIC and REVIEW == ["workflow_workspace"] and "workflow_workspace" in INTERNAL
    assert set(REGISTRY.tools["workflow_workspace"].callers) == {client_id(t) for t in TASKS}
    assert set(REGISTRY.tools["refine_workflow"].callers) == {"ml_assistant"}  # the owner's assistant alone
    assert [t.name for t in REGISTRY.visible_to(None)] == PUBLIC == [t.name for t in REGISTRY.visible_to("cursor")]
    assert [t.name for t in REGISTRY.visible_to("workflow_review")] == PUBLIC + REVIEW
    assert [t.name for t in REGISTRY.visible_to("ml_skill_learner")] == PUBLIC + ["skill_inventory", "skill_save"]
    assert [t.name for t in REGISTRY.visible_to("ml_assistant")] == PUBLIC + ["refine_workflow"]
    assert [t.name for t in REGISTRY.visible_to("ml_team_learn")] == PUBLIC + ["team_item", "team_suggest"]
    assert [t.name for t in REGISTRY.visible_to("ml_team_digest")] == PUBLIC + ["project_moments", "project_draft"]


def test_the_server_lists_exactly_the_registry_for_each_caller(rt):
    outside, wf = rt.clients.mint("cursor"), rt.clients.mint("workflow_review", "Review")
    with TestClient(build_app(rt, "mlc_t"), base_url="http://127.0.0.1:7341") as c:
        for token, want in ((outside, PUBLIC), (None, PUBLIC), ("ml_not-a-token", PUBLIC), (wf, PUBLIC + REVIEW)):
            init = rpc(c, token, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "0"}})
            assert init["instructions"] == REGISTRY.instructions(tuple(REGISTRY.tools[n] for n in want))
            tools = rpc(c, token, "tools/list")["tools"]
            assert [t["name"] for t in tools] == want
            for t in tools:
                decl = REGISTRY.tools[t["name"]]
                assert t["description"] == decl.description
                assert list(t["inputSchema"]["properties"]) == [a.name for a in decl.args]
                assert t["inputSchema"].get("required", []) == [a.name for a in decl.args if a.required]
                assert t["annotations"]["readOnlyHint"] is decl.read_only
        # an outside agent cannot call a tool it was not shown: MCP answers "unknown tool", nothing runs, and one deny
        # receipt (reason unknown_tool) records that it tried, naming a registered tool, never the agent's own string
        for name, recorded in (("workflow_workspace", "workflow_workspace"), ("delete_everything", "unknown")):
            before = rt.ledger.receipts.count()
            out = rpc(c, outside, "tools/call", {"name": name, "arguments": {"action": "context"}})
            assert out["isError"] and "Unknown tool" in out["content"][0]["text"]
            assert rt.ledger.receipts.count() == before + 1
            rec = rt.ledger.receipts.read(1, newest_first=True)[0]
            assert (rec["tool"], rec["client_id"], rec["decision"], rec["reason"], rec["released"]) == (recorded, "cursor", "deny", "unknown_tool", [])
        out = rpc(c, wf, "tools/call", {"name": "workflow_workspace", "arguments": {"action": "context"}})
        assert json.loads(out["content"][0]["text"])["ok"] is True


def test_the_bridge_lists_the_agents_tools_with_the_servers_schemas(rt):
    bridge = build_bridge("http://127.0.0.1:9/mcp", "ml_x")
    tools = asyncio.run(bridge.list_tools())
    assert [t.name for t in tools] == PUBLIC
    with TestClient(build_app(rt, "mlc_t"), base_url="http://127.0.0.1:7341") as c:
        served = {t["name"]: t for t in rpc(c, rt.clients.mint("cursor"), "tools/list")["tools"]}
    for t in tools:
        assert t.description == served[t.name]["description"] and t.input_schema == served[t.name]["inputSchema"]
    assert bridge.instructions == REGISTRY.instructions(tuple(REGISTRY.tools[n] for n in PUBLIC))


def test_replay_and_the_sandbox_call_exactly_what_the_callers_server_lists(rt, tmp_path):
    outside, wf = rt.clients.mint("cursor"), rt.clients.mint("workflow_review", "Review")
    assert call_tool(rt.gate, outside, "workflow_workspace", {"action": "context"}) == {"ok": False, "error": "unknown tool workflow_workspace"}
    assert call_tool(rt.gate, wf, "workflow_workspace", {"action": "context"})["ok"] is True
    for name in PUBLIC + REVIEW:  # every listed tool reaches the gate (no "unknown tool") for a workflow agent
        assert call_tool(rt.gate, wf, name, {"action": "context", "query": "refund", "workflow_id": "x"}) != {"ok": False, "error": f"unknown tool {name}"}
    assert call_tool(rt.gate, wf, "delete_everything", {}) == {"ok": False, "error": "unknown tool delete_everything"}

    (tmp_path / "run").mkdir(exist_ok=True)
    (tmp_path / "run" / "dev-agent-tokens.json").write_text(json.dumps({"cursor": outside}))
    for name in PUBLIC:
        args = {"purpose": "coding_help", "query": "webhook", "task": "fix the webhook", "workflow_id": "x"}
        assert rt.demo_agent("cursor", name, args)["receipt"]["tool"] == name
    with pytest.raises(ValueError, match="tool must be one of: " + ", ".join(PUBLIC)):
        rt.demo_agent("cursor", "workflow_workspace", {"action": "context"})
    assert rt.ledger.receipts.read(1, newest_first=True)[0]["reason"] == "unknown_tool"  # the attempt is on record
    with pytest.raises(ValueError, match="limit"):  # validated as the MCP server validates it
        rt.demo_agent("cursor", "search_memory", {"purpose": "coding_help", "query": "x", "limit": 500})
    out = rt.demo_agent("cursor", "recent_activity", {"purpose": "coding_help", "start": "2000-01-01T00:00:00Z", "app": "Terminal"})
    assert out["receipt"]["tool"] == "recent_activity" and out["args"]["app"] == "Terminal"  # every argument reaches the tool


# Valid arguments by name. A tool with a new required argument must add a value here (the test says which).
SAMPLE = {"purpose": "workflow_mapping", "query": "refund", "task": "refund an order", "workflow_id": "not-a-workflow", "action": "context",
          "name": "a-skill", "description": "What it does.", "instructions": "Steps.", "evidence": [], "scenarios": [],
          "learning": "Check the charge before refunding.",
          # team learning's tools (test_team_learning.py)
          "item_id": "not-an-item", "their_step": 1, "quote": "A sentence from their step.", "what": "Adopt it.", "why": "It helps.",
          # the project agent's tools (test_projects.py)
          "state": "in_progress", "bullets": []}


def test_every_valid_call_by_an_allowed_client_writes_exactly_one_receipt(rt):
    tokens = {None: rt.clients.mint("claude_desktop"), **{c: rt.clients.mint(c, c) for t in REGISTRY if t.callers for c in t.callers}}
    for t in REGISTRY:
        missing = [a.name for a in t.args if a.required and a.name not in SAMPLE]
        assert not missing, f"add a valid value for {missing} ({t.name}) to SAMPLE"
        args = {a.name: SAMPLE[a.name] for a in t.args if a.required}
        callers = sorted(t.callers) if t.callers else [None]
        for who in callers + ["ml_not-a-token"]:
            token = tokens.get(who, who)
            before = rt.ledger.receipts.count()
            out = dispatch(rt.gate, token, t.name, args, strict=True)
            assert rt.ledger.receipts.count() == before + 1, (t.name, who)
            last = rt.ledger.receipts.read(1, newest_first=True)[0]
            assert last["tool"] == t.name and last["client_id"] == (who or "claude_desktop" if who != "ml_not-a-token" else "unknown")
            assert out.get("receipt_id", last["seq"]) == last["seq"]
    # an internal tool called through the gate's Python API by anyone else is refused, with its own receipt
    out = rt.gate.workflow_workspace(tokens[None], "context")
    assert out["ok"] is False and rt.ledger.receipts.get(out["receipt_id"])["reason"] == "not_a_workflow_agent"


def test_only_memory_layers_own_agents_can_be_internal_callers():
    from memoryd.own_agents import is_own

    def tool(callers):
        return Tool(name="x", description="d", summary="s", args=(), handler=lambda call: {}, labels=(Label("x", "x"),), callers=callers)

    assert all(is_own(c) for t in REGISTRY if t.callers for c in t.callers)
    assert tool(frozenset({"workflow_review"})).callable_by("workflow_review")
    for bad in (frozenset({"cursor"}), frozenset({"workflow_review", "owner"}), frozenset()):
        with pytest.raises(ValueError, match="own agents"):
            tool(bad)


def test_a_tool_cannot_register_without_both_label_forms():
    def tool(labels):
        return Tool(name="x", description="d", summary="s", args=(Arg("q", str, "q"),), handler=lambda call, q=None: {}, labels=labels)

    with pytest.raises(ValueError, match="both forms"):
        Label("Reading “{q}”", "")
    with pytest.raises(ValueError, match="must not name content"):
        Label("Reading “{q}”", "Reading {q}")
    with pytest.raises(ValueError, match="must not name content"):
        Label("Reading “{q}”", "Reading “a thing”")
    with pytest.raises(ValueError, match="activity label"):
        tool(())
    with pytest.raises(ValueError, match="activity label"):
        tool(("Reading",))
    assert tool((Label("Reading “{q}”", "Reading"),)).label({"q": "x"}) == "Reading “x”"
    for t in REGISTRY:  # and every registered one has both
        assert t.labels and all(lb.normal.strip() and lb.after_forget.strip() for lb in t.labels)


def test_labels_drop_their_content_after_forget():
    cases = [
        ("search_memory", {"query": "the “refund” for Ravi"}, "Searching memory for “the refund for Ravi”", "Searching memory"),
        ("recent_activity", {"app": "Slack"}, "Reading a work session in Slack", "Reading a work session in Slack"),
        ("activity_summary", {}, "Reading the activity overview", "Reading the activity overview"),
        ("workflow_workspace", {"action": "propose", "assignee": "deepen", "payload": {"title": "Handle a refund"}},
         "Proposing “Handle a refund” → deepen", "Proposing a draft → deepen"),
        ("workflow_workspace", {"action": "handoff", "assignee": "review", "payload": {"title": "Ship it"}},
         "Handing “Ship it” to review", "Handing a draft to review"),
        ("workflow_workspace", {"action": "publish", "payload": {"title": "Ship it"}}, "Publishing “Ship it”", "Publishing a draft"),
        ("workflow_workspace", {"action": "publish"}, "Publishing a draft", "Publishing a draft"),
        ("workflow_workspace", {"action": "context", "draft_id": "d1"}, "Reading a draft", "Reading a draft"),
        ("my_access", {}, "my access", "my access"),
    ]
    for tool, args, label, scrubbed in cases:
        assert describe_call(tool, args) == label
        assert scrub_label(label) == scrubbed
        assert REGISTRY.tools[tool].label(args, after_forget=True) == scrubbed
    assert scrub_label("Searching memory for “refund” was refused") == "Searching memory was refused"
    assert scrub_label("Something older “Ravi Shah”") == "Something older a draft"  # a label no declared shape made
