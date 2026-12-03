"""The two newer MCP tools: recent_activity and request_access."""

import sqlite3

from memoryd.ledger import Ledger


def test_recent_activity_is_in_scope_and_oldest_first(env):
    g, t = env["gate"], env["tokens"]
    out = g.recent_activity(t["cursor"], "coding_help", "last_7d")
    assert out["decision"] == "allow" and 1 <= len(out["items"]) <= 5
    times = [i["time"] for i in out["items"]]
    assert times == sorted(times)
    assert all(i["app"] in {"Code", "Terminal", "Google Chrome"} for i in out["items"])
    assert g.receipts.read()[-1]["tool"] == "recent_activity"


def test_recent_activity_for_meetings_is_audio_only(env):
    out = env["gate"].recent_activity(env["tokens"]["claude_desktop"], "meeting_recap", "today")
    assert out["items"] and all(set(i) <= {"time", "speaker", "text"} for i in out["items"])


def test_request_access_files_a_request_with_the_agents_reason(ienv):
    g, t = ienv["gate"], ienv["tokens"]
    out = g.request_access(t["claude_desktop"], "coding_help", "I need your terminal output\x00 to debug the failing deploy.  ")
    assert out["decision"] == "consent_pending" and out["consent_id"]
    c = ienv["ledger"].consent.get(out["consent_id"])
    assert c["reason"] == "I need your terminal output to debug the failing deploy."
    assert g.receipts.read()[-1]["tool"] == "request_access" and g.receipts.read()[-1]["decision"] == "pending"
    again = g.request_access(t["claude_desktop"], "coding_help", "x" * 500)
    assert again["consent_id"] == out["consent_id"]
    assert len(ienv["ledger"].consent.get(out["consent_id"])["reason"]) == 200


def test_request_access_when_already_granted_or_not_requestable(env):
    g, t = env["gate"], env["tokens"]
    held = g.request_access(t["cursor"], "coding_help")
    assert held["decision"] == "allow" and held["access"]["purpose"] == "coding_help"
    assert g.request_access(t["claude_desktop"], "writing_help")["reason"] == "purpose_not_granted"
    assert g.request_access("ml_nope", "coding_help")["reason"] == "unknown_client"


def test_old_ledgers_gain_the_reason_column(tmp_path):
    db = tmp_path / "ledger.sqlite"
    c = sqlite3.connect(db)
    c.execute("CREATE TABLE consents(id TEXT PRIMARY KEY, client_id TEXT NOT NULL, purpose TEXT NOT NULL, status TEXT NOT NULL, "
              "requested_at INTEGER NOT NULL, request_expires_at INTEGER NOT NULL, requests INTEGER NOT NULL DEFAULT 1, decided_at INTEGER, "
              "duration TEXT, expires_at INTEGER, uses_left INTEGER, grant_json TEXT NOT NULL)")
    c.commit()
    c.close()
    led = Ledger(db)
    assert "reason" in {r[1] for r in led.db.conn().execute("PRAGMA table_info(consents)")}
