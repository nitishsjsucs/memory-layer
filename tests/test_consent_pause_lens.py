"""Consent (pending → approve/deny, expiry, once, revoke, snapshot), pause, and the lens."""

from dataclasses import replace
from datetime import timedelta

import pytest

from memoryd.consent import ConsentError
from memoryd.policy import Grant

from .conftest import NOW

Q = "why did the webhook deploy fail? signature error"


def ask(env, purpose="coding_help", q=Q):
    return env["gate"].search_memory(env["tokens"]["claude_desktop"], purpose, q, "last_7d")


def test_pending_requests_are_reused_and_approval_grants_the_shown_scope(ienv):
    first, again = ask(ienv), ask(ienv)
    assert first["decision"] == again["decision"] == "consent_pending" and first["consent_id"] == again["consent_id"]
    c = ienv["ledger"].consent.get(first["consent_id"])
    assert c["requests"] == 2 and c["status"] == "pending"
    ienv["ledger"].consent.approve(c["id"], "1h", NOW)
    out = ask(ienv)
    assert out["decision"] == "allow" and out["reason"] == "consented" and out["access"]["via"] == "consent"
    assert 1 <= len(out["items"]) <= 3 and all(i["app"] in {"Code", "Terminal"} for i in out["items"])  # no browser in the consent scope
    assert "STRIPE_WEBHOOK_SECRET" not in " ".join(i["text"] for i in out["items"])  # *.env* windows hidden
    assert ienv["gate"].receipts.read()[-1]["grant"] == f"consent:{c['id']}"


def test_approval_expires(ienv):
    cid = ask(ienv)["consent_id"]
    ienv["ledger"].consent.approve(cid, "1h", NOW)
    ienv["later"](1.01)
    out = ask(ienv)
    assert out["decision"] == "consent_pending" and out["consent_id"] != cid
    assert ienv["ledger"].consent.get(cid)["status"] == "expired"


def test_once_allows_exactly_one_search(ienv):
    cid = ask(ienv)["consent_id"]
    ienv["ledger"].consent.approve(cid, "once", NOW)
    assert ask(ienv)["decision"] == "allow"
    assert ask(ienv)["decision"] == "consent_pending"
    assert ienv["ledger"].consent.get(cid)["status"] == "used"


def test_denial_is_remembered_for_an_hour(ienv):
    cid = ask(ienv)["consent_id"]
    ienv["ledger"].consent.deny(cid, NOW)
    assert ask(ienv)["reason"] == "consent_denied"
    ienv["later"](1.1)
    assert ask(ienv)["decision"] == "consent_pending"


def test_revoke_ends_an_approval_and_decisions_are_one_way(ienv):
    cid = ask(ienv)["consent_id"]
    ienv["ledger"].consent.approve(cid, "7d", NOW)
    ienv["ledger"].consent.revoke(cid, NOW)
    assert ask(ienv)["decision"] == "consent_pending"
    with pytest.raises(ConsentError):
        ienv["ledger"].consent.approve(cid, "1h", NOW)
    with pytest.raises(KeyError):
        ienv["ledger"].consent.deny("c_missing", NOW)


def test_unanswered_requests_expire(ienv):
    cid = ask(ienv)["consent_id"]
    ienv["later"](0.2)
    assert ask(ienv)["consent_id"] != cid
    assert ienv["ledger"].consent.get(cid)["status"] == "expired"


def test_a_later_policy_edit_cannot_widen_an_approved_consent(ienv):
    cid = ask(ienv)["consent_id"]
    ienv["ledger"].consent.approve(cid, "1h", NOW)
    p = ienv["policy"]["p"]
    wide = Grant(purpose="coding_help", sources=frozenset({"screen", "audio"}), max_lookback_hours=168, max_items=20, max_chars=8000)
    ienv["policy"]["p"] = replace(p, consent_grants={**p.consent_grants, "coding_help": wide})
    out = ask(ienv)
    assert out["decision"] == "allow" and len(out["items"]) <= 3
    assert all(i.get("app") in {"Code", "Terminal"} for i in out["items"])


def test_my_access_shows_temporary_access(ienv):
    cid = ask(ienv)["consent_id"]
    ienv["ledger"].consent.approve(cid, "today", NOW)
    acc = ienv["gate"].my_access(ienv["tokens"]["claude_desktop"])
    via = {a["purpose"]: a["via"] for a in acc["access"]}
    assert via == {"meeting_recap": "policy", "coding_help": "consent"}
    assert [p["purpose"] for p in acc["can_request"]] == ["call_prep", "team_context", "workflow_mapping"]  # coding_help is held now


def test_pause_denies_everything_without_searching_and_can_expire(ienv):
    spy = ienv["capture"]
    ienv["ledger"].pause.pause(NOW, minutes=30)
    before = spy.calls
    out = ienv["gate"].search_memory(ienv["tokens"]["cursor"], "coding_help", Q)
    assert out["decision"] == "deny" and out["reason"] == "paused" and spy.calls == before
    assert ask(ienv)["reason"] == "paused"  # no consent request is filed while paused
    assert ienv["ledger"].consent.list("pending") == []
    ienv["later"](0.6)
    assert ienv["gate"].search_memory(ienv["tokens"]["cursor"], "coding_help", Q)["decision"] == "allow"
    ienv["ledger"].pause.pause(ienv["clock"]["now"])
    assert ienv["ledger"].pause.status(ienv["clock"]["now"] + timedelta(days=30))["paused"]
    ienv["ledger"].pause.resume()
    assert not ienv["ledger"].pause.is_paused(ienv["clock"]["now"])


def test_lens_shows_what_an_agent_would_get_without_a_receipt(ienv):
    g = ienv["gate"]
    before = g.receipts.count()
    lens = g.lens("cursor", "coding_help", q=Q, time_range="last_7d")
    real = g.search_memory(ienv["tokens"]["cursor"], "coding_help", Q, "last_7d")
    assert lens["items"] == real["items"] and lens["note"] == real.get("note")
    assert g.receipts.count() == before + 1  # only the real search left a receipt
    c = lens["counts"]
    assert c["visible"] + c["hidden"] == 17 and c["hidden_by_reason"]["source_not_allowed"] == 4
    assert any("Sites: docs.python.org, github.com, stackoverflow.com" == line for line in lens["scope"]["lines"])


def test_lens_previews_a_requestable_purpose_and_refuses_unknown_agents(ienv):
    g = ienv["gate"]
    out = g.lens("claude_desktop", "coding_help", q=Q)
    assert out["decision"] == "would_ask" and out["grant_source"] == "consent_template" and len(out["items"]) <= 3
    assert ienv["ledger"].consent.list("pending") == []  # a preview files no request
    assert g.lens("nobody", "coding_help")["reason"] == "unknown_client"
    cid = ask(ienv)["consent_id"]
    prev = g.lens("", "", q=Q, consent_id=cid)
    assert prev["decision"] == "would_ask" and prev["items"] == out["items"]
