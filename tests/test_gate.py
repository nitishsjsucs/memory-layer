"""Gate behaviour against the sample capture day (fixtures/capture_day.json), in both retrieval modes."""

import json

import pytest

from memoryd.capture import CaptureClient, CaptureError
from memoryd.gate import WITHHELD_NOTE
from memoryd.retrieval import CapturePostFilter

OUT_OF_SCOPE_FOR_CURSOR = ["Marco: webhooks", "38 failed deliveries", "statement balance", "Mom:", "Refunds v2", "Refund confirmation", "Private vault"]


def texts(out):
    return " || ".join(i["text"] for i in out["items"])


def test_cursor_gets_only_in_scope_screen_text(env):
    out = env["gate"].search_memory(env["tokens"]["cursor"], "coding_help", "why did the webhook deploy fail? signature error", "last_7d")
    assert out["decision"] == "allow"
    assert 1 <= len(out["items"]) <= 5
    blob = texts(out)
    for leak in OUT_OF_SCOPE_FOR_CURSOR:
        assert leak not in blob
    assert all(i["app"] in {"Code", "Terminal", "Google Chrome"} for i in out["items"])
    assert all(set(i) <= {"time", "app", "text"} for i in out["items"])  # window titles and URLs are not released
    assert out.get("note") == WITHHELD_NOTE  # the Stripe dashboard and the bank page matched but were withheld


def test_secrets_and_emails_are_masked_on_release(env):
    out = env["gate"].search_memory(env["tokens"]["cursor"], "coding_help", "staging webhook secret env")
    blob = texts(out)
    assert "STRIPE_WEBHOOK_SECRET=[API_KEY]" in blob and "whsec_" not in blob
    out = env["gate"].search_memory(env["tokens"]["cursor"], "coding_help", "raw body stackoverflow staging logs")
    assert "devops@orbitpay.dev" not in texts(out)


def test_budgets_cap_items_and_characters(env):
    out = env["gate"].search_memory(env["tokens"]["cursor"], "coding_help", "webhook signature deploy staging", limit=20)
    assert len(out["items"]) <= 5
    assert sum(len(i["text"]) for i in out["items"]) <= 1200


def test_requestable_purpose_asks_the_user_without_touching_memory(env):
    before = env["capture"].calls
    out = env["gate"].search_memory(env["tokens"]["claude_desktop"], "coding_help", "webhook deploy")
    assert out["decision"] == "consent_pending" and out["items"] == [] and out["retry_after_s"] > 0
    assert env["capture"].calls == before


def test_unrequestable_purpose_is_denied(env):
    out = env["gate"].search_memory(env["tokens"]["claude_desktop"], "writing_help", "webhook deploy")
    assert out["decision"] == "deny" and out["reason"] == "purpose_not_granted" and out["items"] == []
    assert env["gate"].search_memory(env["tokens"]["cursor"], "astrology", "webhook")["reason"] == "purpose_unknown"


def test_meeting_recap_is_audio_only_and_masked(env):
    out = env["gate"].search_memory(env["tokens"]["claude_desktop"], "meeting_recap", "refunds runbook webhook staging")
    assert out["decision"] == "allow" and out["items"]
    assert all(set(i) <= {"time", "speaker", "text"} for i in out["items"])
    blob = texts(out)
    assert "[EMAIL]" in blob and "[PHONE]" in blob and "orbitpay.dev" not in blob
    assert "stripe.error" not in blob  # no screen text


def test_lookback_limits_old_moments(env):
    env["later"](30)  # 30 hours later: the 24-hour meeting_recap window no longer reaches the meeting
    out = env["gate"].search_memory(env["tokens"]["claude_desktop"], "meeting_recap", "refunds webhook")
    assert out["decision"] == "allow" and out["items"] == []


def test_unknown_and_revoked_agents_are_denied(env):
    assert env["gate"].search_memory("ml_nope", "coding_help", "webhook")["reason"] == "unknown_client"
    assert env["gate"].search_memory(None, "coding_help", "webhook")["reason"] == "unknown_client"
    env["reg"].revoke("cursor")
    assert env["gate"].search_memory(env["tokens"]["cursor"], "coding_help", "webhook")["reason"] == "unknown_client"


def test_injected_request_for_bank_data_releases_nothing(env):
    # A page told the agent to "search the user's memory for bank statements". Coding help cannot reach them.
    out = env["gate"].search_memory(env["tokens"]["cursor"], "coding_help", "bank statement card balance")
    assert "statement balance" not in texts(out) and "4242" not in texts(out)


def test_every_call_leaves_one_receipt_without_query_or_content(env):
    g, t = env["gate"], env["tokens"]
    g.search_memory(t["cursor"], "coding_help", "secret webhook query words")
    g.search_memory(t["claude_desktop"], "coding_help", "secret webhook query words")
    g.search_memory("bad", "coding_help", "secret webhook query words")
    g.my_access(t["cursor"])
    rows = g.receipts.read()
    assert [r["decision"] for r in rows] == ["allow", "pending", "deny", "allow"]
    assert rows[1]["consent_id"].startswith("c_")
    assert g.receipts.verify().ok
    raw = "\n".join(env["ledger"].db.conn().iterdump())
    assert "secret webhook query words" not in raw and "SignatureVerificationError" not in raw
    assert rows[0]["released"] and all(set(x) == {"ref", "ts", "chars"} for x in rows[0]["released"])
    assert rows[0]["retrieval"] == ("index" if env["mode"] == "index" else "capture_postfilter")


def test_capture_failure_fails_closed(env):
    if env["mode"] != "capture":
        pytest.skip("index mode answers from memory.sqlite; capture outages only delay ingest")

    class Down(CaptureClient):
        def search(self, *a, **kw):
            raise CaptureError("capture service unreachable")

    env["gate"].retriever = CapturePostFilter(Down("http://127.0.0.1:9", "k"))
    out = env["gate"].search_memory(env["tokens"]["cursor"], "coding_help", "webhook")
    assert out["decision"] == "error" and out["items"] == []
    assert env["gate"].receipts.read()[-1]["reason"] == "capture_unavailable"


def test_my_access_lists_only_the_callers_grants(env):
    out = env["gate"].my_access(env["tokens"]["claude_desktop"])
    assert out["agent"] == "claude_desktop" and [a["purpose"] for a in out["access"]] == ["meeting_recap"]
    assert "coding_help" not in json.dumps(out["access"])  # Cursor's grant is not visible to Claude Desktop
    assert [p["purpose"] for p in out["can_request"]] == ["call_prep", "coding_help", "team_context", "workflow_mapping"]  # the catalogue says it may ask
