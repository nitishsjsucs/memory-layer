"""The guided demo's sandbox-only endpoints: real gate calls, a full reset, and a tamper check on a copy."""

import json

import pytest
from starlette.testclient import TestClient

from memoryd.config import Settings
from memoryd.runtime import build_runtime
from memoryd.server import build_app

from .conftest import NOW, fixture_capture

CONSOLE = "mlc_demo_console"


def make(tmp_path, monkeypatch, demo: bool):
    monkeypatch.delenv("MEMORYLAYER_POLICY", raising=False)
    s = Settings(home=tmp_path, host="127.0.0.1", port=7341, capture_url="http://capture", capture_key="k", notify=False, demo=demo)
    rt = build_runtime(s, clock=lambda: NOW, capture=fixture_capture())
    tokens = {"cursor": rt.clients.mint("cursor", "Cursor"), "claude_desktop": rt.clients.mint("claude_desktop", "Claude Desktop")}
    (tmp_path / "run").mkdir(exist_ok=True)
    (tmp_path / "run" / "dev-agent-tokens.json").write_text(json.dumps(tokens))
    c = TestClient(build_app(rt, CONSOLE), base_url="http://127.0.0.1:7341")
    c.headers["Authorization"] = f"Bearer {CONSOLE}"
    rt.ingest_now()
    return c, rt


def test_demo_endpoints_do_not_exist_outside_the_sandbox(tmp_path, monkeypatch):
    c, _ = make(tmp_path, monkeypatch, demo=False)
    assert c.get("/v1/status").json()["demo"] is False
    for path in ("/v1/demo/agent", "/v1/demo/reset", "/v1/demo/tamper"):
        assert c.post(path, json={}).status_code in (404, 405)


def test_demo_agent_calls_go_through_the_gate_and_leave_receipts(tmp_path, monkeypatch):
    c, rt = make(tmp_path, monkeypatch, demo=True)
    out = c.post("/v1/demo/agent", json={"agent": "cursor", "tool": "search_memory",
                                         "args": {"query": "why did the webhook deploy fail? signature error", "purpose": "coding_help"}}).json()
    assert out["result"]["decision"] == "allow" and out["result"]["items"]
    assert out["receipt"]["seq"] == out["result"]["receipt_id"] and out["receipt"]["client_id"] == "cursor"
    pend = c.post("/v1/demo/agent", json={"agent": "claude_desktop", "tool": "request_access",
                                          "args": {"purpose": "coding_help", "reason": "to debug the deploy"}}).json()
    assert pend["result"]["decision"] == "consent_pending" and pend["receipt"]["tool"] == "request_access"
    who = c.post("/v1/demo/agent", json={"agent": "stranger", "tool": "search_memory", "args": {"query": "x", "purpose": "coding_help"}}).json()
    assert who["result"]["reason"] == "unknown_client"
    assert c.post("/v1/demo/agent", json={"agent": "cursor", "tool": "delete_everything"}).status_code == 400


def test_reset_restores_the_sample_day_and_empties_the_ledger(tmp_path, monkeypatch):
    c, rt = make(tmp_path, monkeypatch, demo=True)
    c.post("/v1/demo/agent", json={"agent": "cursor", "tool": "my_access"})
    c.post("/v1/pause", json={"minutes": 15})
    c.post("/v1/forget", json={"from": "2000-01-01T00:00:00Z", "to": "2100-01-01T00:00:00Z"})
    assert c.get("/v1/status").json()["index"]["moments"] == 0
    rep = c.post("/v1/demo/reset").json()
    assert rep["added"] == 17 and rep["excluded"] == 1
    st = c.get("/v1/status").json()
    assert st["index"]["moments"] == 17 and st["receipts"] == 0 and st["paused"] is False and st["consent_pending"] == 0
    assert st["capture"]["recording"] == {"screen": True, "audio": True}


def test_tamper_check_edits_only_a_copy(tmp_path, monkeypatch):
    c, rt = make(tmp_path, monkeypatch, demo=True)
    c.post("/v1/demo/agent", json={"agent": "cursor", "tool": "search_memory", "args": {"query": "webhook", "purpose": "coding_help"}})
    c.post("/v1/demo/agent", json={"agent": "stranger", "tool": "search_memory", "args": {"query": "webhook", "purpose": "coding_help"}})
    out = c.post("/v1/demo/tamper").json()
    assert out["edited_seq"] == 2 and out["edited"] == "deny → allow"
    assert out["copy"]["ok"] is False and out["copy"]["first_bad_seq"] == 2
    assert out["original"] == {"ok": True, "count": 2}


def test_each_replayable_run_says_how_it_was_made_from_its_own_fixture(tmp_path, monkeypatch):
    """The console labels a replay "recorded" or "sample" from the fixture's `made` field, so the label is true either way:
    the workflow agents' run was recorded from a model; the skill, automation and team runs were written by hand."""
    c, _ = make(tmp_path, monkeypatch, demo=True)
    hand = {"made": "by_hand", "model": None}
    assert c.get("/v1/workflows/agents").json()["sample"] == {"made": "recorded", "model": "opus"}
    assert c.get("/v1/skills").json()["learner"]["sample"] == hand
    assert c.get("/v1/automations").json()["samples"] == {"finder": hand, "test": hand}
    assert c.get("/v1/team").json()["suggest"]["sample"] == hand
    assert c.get("/v1/team/suggestions").json()["sample"] == hand

    from memoryd.samples import sample

    fx = tmp_path / "run.json"
    fx.write_text(json.dumps({"made": "recorded", "model": "sonnet", "calls": []}))
    assert sample(fx) == {"made": "recorded", "model": "sonnet"}  # a real recording swapped in is labelled as one
    fx.write_text(json.dumps({"model": "sonnet", "calls": [], "padding": "x"}))
    assert sample(fx) == {"made": "by_hand", "model": None}  # nothing says recorded: never called recorded

    real, _ = make(tmp_path / "real", monkeypatch, demo=False)
    assert real.get("/v1/workflows/agents").json()["sample"] is None and real.get("/v1/automations").json()["samples"] is None
    assert real.get("/v1/skills").json()["learner"]["sample"] is None
