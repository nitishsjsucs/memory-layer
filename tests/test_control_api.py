"""Control API (docs/control-api.md) through the real Starlette app, with the sample capture day."""

from datetime import timedelta

import pytest
from starlette.testclient import TestClient

from memoryd.config import Settings
from memoryd.runtime import build_runtime
from memoryd.server import build_app

from .conftest import NOW, fixture_capture

CONSOLE = "mlc_test_console_token"


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.delenv("MEMORYLAYER_POLICY", raising=False)
    s = Settings(home=tmp_path, host="127.0.0.1", port=7341, capture_url="http://capture", capture_key="k", notify=False)
    clock = {"now": NOW}
    rt = build_runtime(s, clock=lambda: clock["now"], capture=fixture_capture())
    tokens = {"cursor": rt.clients.mint("cursor", "Cursor"), "claude_desktop": rt.clients.mint("claude_desktop", "Claude Desktop")}
    client = TestClient(build_app(rt, CONSOLE), base_url="http://127.0.0.1:7341")
    client.headers["Authorization"] = f"Bearer {CONSOLE}"
    rt.ingest_now()
    return {"c": client, "rt": rt, "tokens": tokens, "clock": clock}


def test_every_control_route_needs_the_console_token(api):
    anon = TestClient(api["c"].app, base_url="http://127.0.0.1:7341")
    for method, path in [("GET", "/v1/status"), ("GET", "/v1/receipts"), ("POST", "/v1/pause"), ("GET", "/v1/search"),
                         ("POST", "/v1/lens"), ("GET", "/v1/consent"), ("DELETE", "/v1/agents/cursor"), ("POST", "/v1/agents")]:
        assert anon.request(method, path).status_code == 401, path
        assert anon.request(method, path, headers={"Authorization": f"Bearer {api['tokens']['cursor']}"}).status_code == 401, path
    assert anon.get("/health").status_code == 200


def test_status_search_and_policy(api):
    c = api["c"]
    st = c.get("/v1/status").json()
    assert st["paused"] is False and st["index"]["moments"] == 17 and st["capture"]["ok"] and st["agents"] == 2
    res = c.get("/v1/search", params={"q": "webhook", "source": "screen"}).json()
    assert res["total"] >= 5 and all(r["source"] == "screen" for r in res["results"])
    timeline = c.get("/v1/search", params={"limit": 2000}).json()
    assert timeline["total"] == 17 and timeline["results"][0]["ts"] >= timeline["results"][-1]["ts"]
    pol = c.get("/v1/policy").json()
    assert {p["id"]: p["requestable"] for p in pol["purposes"]} == {"coding_help": True, "meeting_recap": True, "writing_help": False,
                                                                       "workflow_mapping": True, "call_prep": True,
                                                                       "skill_learning": False,
                                                                       "find_automations": False, "automation": False,
                                                                       "owner_assistant": False,
                                                                       "team_learning": False,  # team learning: never requestable
                                                                       "team_context": True, "team_digest": False}  # shared project context
    assert pol["grants"]["cursor"][0]["scope"][0] == "Screen text only"


def test_consent_round_trip_through_the_console(api):
    c, gate, t = api["c"], api["rt"].gate, api["tokens"]
    pending = gate.search_memory(t["claude_desktop"], "coding_help", "webhook deploy failed")
    cards = c.get("/v1/consent").json()["consent"]
    assert [x["id"] for x in cards] == [pending["consent_id"]] and cards[0]["agent_name"] == "Claude Desktop"
    assert cards[0]["scope"][1] == "Apps: Code, Cursor, Terminal, iTerm2"
    prev = c.get(f"/v1/consent/{pending['consent_id']}/preview", params={"q": "webhook deploy failed"}).json()
    assert prev["decision"] == "would_ask" and prev["items"]
    assert c.post(f"/v1/consent/{pending['consent_id']}/approve", json={"duration": "forever"}).status_code == 400
    ok = c.post(f"/v1/consent/{pending['consent_id']}/approve", json={"duration": "1h"}).json()
    assert ok["status"] == "approved" and ok["expires_at"]
    assert gate.search_memory(t["claude_desktop"], "coding_help", "webhook deploy failed")["decision"] == "allow"
    agents = {a["id"]: a for a in c.get("/v1/agents").json()["agents"]}
    assert agents["claude_desktop"]["temporary"][0]["purpose"] == "coding_help"
    assert agents["claude_desktop"]["last_request"]["decision"] == "allow"
    assert c.post(f"/v1/consent/{pending['consent_id']}/revoke").json()["status"] == "revoked"
    assert c.post("/v1/consent/c_nope/deny").status_code == 404


def test_pause_resume_and_receipts(api):
    c, gate, t = api["c"], api["rt"].gate, api["tokens"]
    assert c.post("/v1/pause", json={"minutes": 0}).status_code == 400
    assert c.post("/v1/pause", json={"minutes": 15}).json()["paused"] is True
    assert gate.search_memory(t["cursor"], "coding_help", "webhook")["reason"] == "paused"
    resumed = c.post("/v1/resume").json()
    assert resumed["paused"] is False and resumed["capture"]["recording"] == {"screen": True, "audio": True}
    assert gate.search_memory(t["cursor"], "coding_help", "webhook")["decision"] == "allow"
    rows = c.get("/v1/receipts").json()["receipts"]
    assert [r["decision"] for r in rows] == ["allow", "deny"]  # newest first
    assert c.get("/v1/receipts", params={"decision": "deny"}).json()["receipts"][0]["reason"] == "paused"
    v = c.get("/v1/receipts/verify").json()
    assert v["ok"] and v["count"] == 2 and v["head"] == rows[0]["record_hash"]


def test_lens_and_agent_management(api):
    c = api["c"]
    lens = c.post("/v1/lens", json={"agent": "cursor", "purpose": "coding_help", "q": "webhook signature"}).json()
    assert lens["decision"] == "allow" and lens["items"] and len(lens["moments"]) == lens["counts"]["visible"] + lens["counts"]["hidden"]
    assert c.post("/v1/lens", json={"agent": "cursor"}).status_code == 400
    new = c.post("/v1/agents", json={"id": "claude_code", "name": "Claude Code"}).json()
    assert new["token"].startswith("ml_") and new["token"] in new["snippets"]["claude_code"]
    assert c.post("/v1/agents", json={"id": "Bad Id"}).status_code == 400
    assert c.delete("/v1/agents/claude_code").json() == {"revoked": True}
    assert c.delete("/v1/agents/nobody").status_code == 404


def test_cors_allows_only_local_console_origins(api):
    c = api["c"]
    pre = {"Access-Control-Request-Method": "GET", "Access-Control-Request-Headers": "authorization"}
    ok = c.options("/v1/status", headers={"Origin": "http://localhost:5173", **pre})
    assert ok.headers.get("access-control-allow-origin") == "http://localhost:5173"
    assert c.options("/v1/status", headers={"Origin": "tauri://localhost", **pre}).headers.get("access-control-allow-origin") == "tauri://localhost"
    evil = c.options("/v1/status", headers={"Origin": "https://evil.example", **pre})
    assert "access-control-allow-origin" not in evil.headers


def _recording(api):
    return api["rt"].capture._http.app.state.recording


def test_pause_stops_the_capture_services_recording_and_resume_restarts_it(api):
    c, rt = api["c"], api["rt"]
    out = c.post("/v1/pause", json={"minutes": None}).json()
    assert out["capture"]["recording"] == {"screen": False, "audio": False}
    assert _recording(api) == {"screen_paused": True, "audio_running": False}
    assert c.get("/v1/status").json()["capture"]["recording"] == {"screen": False, "audio": False}
    out = c.post("/v1/resume").json()
    assert out["capture"]["recording"] == {"screen": True, "audio": True}
    assert _recording(api) == {"screen_paused": False, "audio_running": True}


def test_timed_pause_resumes_recording_when_it_expires(api):
    rt = api["rt"]
    api["c"].post("/v1/pause", json={"minutes": 15})
    assert _recording(api)["screen_paused"]
    api["clock"]["now"] = NOW + timedelta(minutes=16)
    rt.reconcile_capture()  # the runtime runs this every 5 s
    assert _recording(api) == {"screen_paused": False, "audio_running": True}


def test_a_restarted_capture_service_is_paused_again(api):
    rt = api["rt"]
    api["c"].post("/v1/pause", json={"minutes": None})
    _recording(api).update(screen_paused=False, audio_running=True)  # the capture service came back up recording
    assert rt.reconcile_capture()["recording"] == {"screen": False, "audio": False}


def test_memoryd_never_resumes_what_it_did_not_pause(api):
    _recording(api)["audio_running"] = False  # the user switched audio off in the capture service
    api["rt"].reconcile_capture()
    assert _recording(api)["audio_running"] is False


def test_policy_exclusions_become_capture_flags():
    from memoryd.capture import capture_args
    from memoryd.policy import Exclusions

    ex = Exclusions(apps=frozenset({"1password"}), window_globs=("*incognito*", "*a*b*", "gmail*"), url_domains=frozenset({"chase.com"}))
    assert capture_args(ex) == ["--ignored-windows", "1password::", "--ignored-windows", "::incognito", "--ignored-windows", "::gmail",
                                "--url-block", "chase.com", "--url-block", "chase.com:subdomains"]


def _fixture_moments(api):
    return api["rt"].capture.search(None, content_type="all", limit=1000)


def test_forget_deletes_the_range_everywhere_and_leaves_a_receipt(api):
    c, rt = api["c"], api["rt"]
    before = c.get("/v1/status").json()["index"]["moments"]
    out = c.post("/v1/forget", json={"from": "2000-01-01T00:00:00Z", "to": "2100-01-01T00:00:00Z"}).json()
    assert out["index"]["moments"] == before and out["capture"]["frames_deleted"] > 0 and out["capture_error"] is None
    assert c.get("/v1/status").json()["index"]["moments"] == 0
    assert _fixture_moments(api) == []
    r = c.get("/v1/receipts").json()["receipts"][0]
    assert r["tool"] == "forget" and r["client_id"] == "owner" and r["deleted"]["index"]["moments"] == before
    assert c.get("/v1/receipts/verify").json()["ok"]
    assert c.post("/v1/forget", json={}).status_code == 400
    assert c.post("/v1/forget", json={"last_minutes": 0}).status_code == 400


def test_forgotten_ranges_never_come_back_even_if_capture_kept_them(api):
    from memoryd.capture import CaptureError, CaptureControl

    rt = api["rt"]
    original = CaptureControl.delete_range

    def refuse(self, start, end):
        raise CaptureError("capture service refused the delete (500)")

    CaptureControl.delete_range = refuse
    try:
        out = rt.forget(NOW - timedelta(hours=24), NOW)
    finally:
        CaptureControl.delete_range = original
    assert out["capture"] is None and "refused" in out["capture_error"] and out["index"]["moments"] > 0
    assert _fixture_moments(api)  # the capture service still has them...
    rt.index.set_cursor("ocr", NOW - timedelta(days=30), NOW, 0)  # ...and a full re-read is forced
    rep = rt.ingest_now()
    assert rep["added"] == 0 and rep["forgotten_skipped"] > 0
    assert rt.index.stats()["moments"] == 0


def test_retention_deletes_old_moments_from_the_index(api):
    from dataclasses import replace

    rt = api["rt"]
    pol = rt.policy()
    rt.ingestor.policy = lambda: replace(pol, ingest=replace(pol.ingest, retention_days=1))
    api["clock"]["now"] = NOW + timedelta(days=2)
    rt.ingestor.clock = lambda: api["clock"]["now"]
    rep = rt.ingestor.run_once().to_dict()
    assert rep["expired"] == 17 and rt.index.stats()["moments"] == 0
