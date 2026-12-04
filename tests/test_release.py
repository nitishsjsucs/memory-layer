"""What leaves the gate: every released string masked and counted (whatever field it sits in), workspace receipts that
list what they cite, honest "cut short" and "at least" signals, and content-free change events.

The planted moments are written straight into the index, as if ingest had missed them, so the release path alone has to
mask them: an email in a window title, a phone number in a speaker name, an API key and a session token in a URL.
"""

import json
from datetime import timedelta

import pytest

from memoryd.capture import Moment
from memoryd.config import REPO_ROOT
from memoryd.db import iso
from memoryd.gate import CUT_SHORT_NOTE
from memoryd.tools.workspace import _citations
from memoryd.workflows.agents import client_id

from .conftest import NOW
from .test_workflows import Agent, make_rt, refund_payload, release_payload, review, run_cycle

WF = "workflow_mapping"
EMAIL, PHONE, KEY, SESSION, FRAG = "kai.planted@orbitpay.dev", "(415) 555-0142", "sk_live_PLANTED1234567890", "PLANTEDSESSION99", "PLANTEDFRAG"
RAW = (EMAIL, PHONE, "555-0142", KEY, SESSION, FRAG)
SCREEN = Moment("ax:9001", NOW - timedelta(minutes=40), "screen", "Quokka invoice reconciliation for the March batch is ready to send",
                app="Google Chrome", window=f"Invoice for {EMAIL} · Orbit Admin",
                url=f"https://admin.orbitpay.dev/keys/{KEY}/view?session={SESSION}#{FRAG}", text_source="accessibility")
AUDIO = Moment("audio:9002", NOW - timedelta(minutes=35), "audio", "Quokka invoice call: we agreed to reconcile the March batch on Friday",
               speaker=f"Kai {PHONE}", text_source="transcript")
HELPER = """
  orbit_helper:
    grants:
      workflow_mapping:
        sources: [screen, input, audio]
        allow_apps: [Google Chrome]
        allow_url_domains: [orbitpay.dev]
        max_lookback_hours: 720
        fields: [time, source, app, window, url, speaker, text]
        max_items: 20
        max_chars: 20000
        redact: [EMAIL, PHONE, API_KEY, CARD]
"""


@pytest.fixture
def rt(tmp_path, monkeypatch):
    monkeypatch.delenv("MEMORYLAYER_POLICY", raising=False)
    return make_rt(tmp_path)


@pytest.fixture
def planted(tmp_path, monkeypatch):
    """The sample week plus the planted moments, an outside agent granted every field, and workflow agents that also
    read audio and speakers (so every field that can carry a planted value is released somewhere)."""
    monkeypatch.delenv("MEMORYLAYER_POLICY", raising=False)
    text = (REPO_ROOT / "policy" / "policy.yaml").read_text()
    text = text.replace("workflow_mapping: &workflow_agents\n        sources: [screen, input]",
                        "workflow_mapping: &workflow_agents\n        sources: [screen, input, audio]")
    text = text.replace("fields: [time, source, app, window, url, text]", "fields: [time, source, app, window, url, speaker, text]")
    (tmp_path / "policy.yaml").write_text(text + HELPER)
    rt = make_rt(tmp_path)
    rt.index.add([SCREEN, AUDIO], now=NOW)
    return rt


def clean(out) -> str:
    blob = json.dumps(out, ensure_ascii=False)
    leaked = [v for v in RAW if v in blob]
    assert not leaked, leaked
    return blob


def receipt(rt, out) -> dict:
    return rt.ledger.receipts.get(out["receipt_id"])


def test_planted_values_never_leave_in_any_field(planted):
    rt = planted
    since = iso(NOW - timedelta(hours=1))
    callers = {"outside agent": rt.clients.mint("orbit_helper", "Orbit helper"), "workflow agent": rt.clients.mint(client_id("discover"), "Discover")}
    for who, tok in callers.items():
        g = rt.gate
        found = g.search_memory(tok, WF, "quokka invoice")
        recent = g.recent_activity(tok, WF)
        forward = g.recent_activity(tok, WF, start=since)
        summary = g.activity_summary(tok, WF, start=since)
        day = g.reconstruct_day(tok, WF, "today")
        for out in (found, recent, forward, summary, day):
            assert out["decision"] == "allow", (who, out)
            clean(out)
        for out in (found, recent, forward):  # each releases both planted moments with every field
            blob = clean(out)
            assert "Invoice for [EMAIL] · Orbit Admin" in blob and "Kai [PHONE]" in blob, who
            assert "https://admin.orbitpay.dev/keys/[API_KEY]/view?session" in blob, who  # the name stays, its value and the fragment go
            rec = receipt(rt, out)
            assert rec["masked"]["EMAIL"] >= 1 and rec["masked"]["PHONE"] >= 1 and rec["masked"]["API_KEY"] >= 1, (who, rec["masked"])
            sizes = {r["ref"]: r["chars"] for r in rec["released"]}
            item = next(i for i in out["items"] if i.get("window"))
            assert sizes["ax:9001"] == sum(len(item.get(f) or "") for f in ("text", "app", "window", "url"))
            assert int(rec["budget"]["chars"].split("/")[0]) == sum(sizes.values())
        blob = clean(summary)
        assert "[EMAIL]" in blob and "[PHONE]" in blob
        rec = receipt(rt, summary)
        assert rec["masked"]["EMAIL"] >= 1 and rec["masked"]["PHONE"] >= 1

    # the workflow agents' own workspace: what an agent wrote is masked on the way back to any agent
    d = Agent(rt, "discover", tok=callers["workflow agent"])
    rev = d.ws("start")["revision"]
    out = d.ws("propose", expected_revision=rev, assignee="deepen", payload={"title": f"Invoices for {EMAIL}", "researchNotes": f"Call {PHONE}, key {KEY}"},
               note=f"Seen with {EMAIL}")
    assert out["ok"], out
    ctx = Agent(rt, "deepen").ctx(draft_id=out["draft_id"])
    blob = clean(ctx)
    assert "Invoices for [EMAIL]" in blob and "[PHONE]" in blob and "[API_KEY]" in blob
    assert receipt(rt, ctx)["masked"]["EMAIL"] >= 1

    # the owner's lens shows exactly what that agent would get
    lens = rt.gate.lens("orbit_helper", WF, q="quokka invoice", time_range="last_24h")
    blob = clean(lens)
    assert lens["items"] == rt.gate.search_memory(callers["outside agent"], WF, "quokka invoice", "last_24h")["items"]
    assert "Invoice for [EMAIL]" in blob and "Kai [PHONE]" in blob


def test_fields_the_grant_does_not_release_never_leave(planted):
    tok = planted.clients.mint("cursor")  # coding_help releases time, app and text only
    planted.index.add([Moment("ax:9003", NOW - timedelta(minutes=30), "screen", "Terminal shows the deploy log for the quokka build",
                              app="Terminal", window=f"deploy — {EMAIL}", url=None)], now=NOW)
    summary = planted.gate.activity_summary(tok, "coding_help", start=iso(NOW - timedelta(hours=1)))["summary"]
    found = planted.gate.search_memory(tok, "coding_help", "quokka deploy log")
    assert any("quokka build" in i["text"] for i in found["items"]) and "quokka build" in json.dumps(summary)
    for blob in (clean(summary), clean(found)):
        assert "deploy — [EMAIL]" not in blob and "Orbit Admin" not in blob and "orbitpay.dev/keys" not in blob
    assert all(set(i) <= {"time", "app", "text"} for i in found["items"])
    texts = summary["key_texts"] + summary["snippets"] + summary["audio_summary"]["top_transcriptions"]
    assert "windows" not in summary and not any("window" in t or "speaker" in t for t in texts)  # a section needing titles is left out


def test_workspace_receipts_list_every_cited_moment_and_its_size(rt):
    run_cycle(rt, [refund_payload, release_payload], tamper=False)
    rv = Agent(rt, "review", tok=rt.clients.mint(client_id("review"), "Review"))
    wid = rt.catalog.workflows()[0]["id"]
    out = rv.ctx(workflow_id=wid)
    rec = receipt(rt, out)
    cites = [c for c in _citations(out) if c.get("quote") and c["timestamp"][:2] == "20"]  # not the output contract's example
    assert cites and rec["released"]
    by_ts = {}
    for r in rec["released"]:
        by_ts[r["ts"]] = by_ts.get(r["ts"], 0) + r["chars"]
    for c in cites:
        assert by_ts.get(c["timestamp"], 0) >= len(c["quote"]), c
    assert all(r["ref"].startswith(("ax:", "frame:", "audio:", "input:")) for r in rec["released"])
    assert "masked" in rec and "budget" not in rec  # the workspace is not charged to the budget, and says so by omission


def test_a_read_cut_short_and_an_at_least_count_say_so(rt, monkeypatch):
    idx = rt.index
    read, classify, withheld = idx.read_window, idx.classify_window, idx.withheld
    tok = rt.clients.mint(client_id("discover"), "Discover")
    whole = rt.gate.activity_summary(tok, WF, start=iso(NOW - timedelta(days=3)))
    assert "cut_short" not in whole and "cut_short" not in receipt(rt, whole) and "at_least" not in receipt(rt, whole)["withheld"]

    monkeypatch.setattr(idx, "read_window", lambda *a, **k: read(*a, **{"limit": 5, **k}))
    monkeypatch.setattr(idx, "classify_window", lambda *a, **k: classify(*a, **{"limit": 5, **k}))
    monkeypatch.setattr(idx, "withheld", lambda scope, fts, cap=1: withheld(scope, fts, 1))
    for out in (rt.gate.activity_summary(tok, WF, start=iso(NOW - timedelta(days=3))), rt.gate.reconstruct_day(tok, WF, "yesterday")):
        rec = receipt(rt, out)
        assert out["cut_short"] == {**rec["cut_short"], "note": CUT_SHORT_NOTE}
        assert rec["cut_short"]["kept"] == "newest" and rec["cut_short"]["cutoff"]
        assert rec["withheld"]["at_least"] is True
    assert rt.gate.lens("workflow_discover", WF, time_range="last_7d")["cut_short"]["kept"] == "newest"
    found = rt.gate.search_memory(rt.clients.mint("cursor"), "coding_help", "refund order ticket", "last_7d")
    rec = receipt(rt, found)
    assert rec["withheld"] == {"count": 1, "by_reason": rec["withheld"]["by_reason"], "at_least": True}
    assert found["note"] and "count" not in json.dumps(found)  # the agent gets the fixed note, never the count


def test_receipts_consents_and_pause_signal_the_console_without_content(rt):
    q = rt.events.subscribe()
    cursor, desktop = rt.clients.mint("cursor"), rt.clients.mint("claude_desktop")

    def drain():
        out = []
        while not q.empty():
            out.append(q.get_nowait())
        for ev in out:  # ids, statuses and decisions only
            assert set(ev) - {"seq", "kind", "at"} <= {"receipt_seq", "client_id", "tool", "decision", "id", "status", "paused"}, ev
        return [{k: v for k, v in ev.items() if k not in ("seq", "at")} for ev in out]

    out = rt.gate.search_memory(cursor, "coding_help", "webhook deploy")
    assert drain() == [{"kind": "receipt", "receipt_seq": out["receipt_id"], "client_id": "cursor", "tool": "search_memory", "decision": "allow"}]
    out = rt.gate.request_access(desktop, "coding_help", "to read the deploy log")
    cid = out["consent_id"]
    assert drain() == [{"kind": "consent", "id": cid, "status": "pending"},
                       {"kind": "receipt", "receipt_seq": out["receipt_id"], "client_id": "claude_desktop", "tool": "request_access", "decision": "pending"}]
    rt.ledger.consent.approve(cid, "once", NOW)
    assert drain() == [{"kind": "consent", "id": cid, "status": "approved"}]
    rt.gate.search_memory(desktop, "coding_help", "deploy")
    assert [e["kind"] for e in drain()] == ["consent", "receipt"]
    assert rt.ledger.consent.get(cid)["status"] == "used"
    rt.ledger.pause.pause(NOW, 15)
    rt.ledger.pause.resume()
    assert drain() == [{"kind": "pause", "paused": True}, {"kind": "pause", "paused": False}]
    assert not hasattr(rt.gate, "events") and all(v is not rt for v in vars(rt.gate).values())  # the gate holds no runtime


def _entries(v, path="answer"):
    """Every list of dicts in an answer, with where it sits."""
    if isinstance(v, dict):
        for k, x in v.items():
            yield from _entries(x, f"{path}.{k}")
    elif isinstance(v, list):
        if v and all(isinstance(x, dict) for x in v):
            yield path, v
        for x in v:
            yield from _entries(x, path)


def _no_nulls(v, path="answer"):
    if isinstance(v, dict):
        for k, x in v.items():
            assert x is not None, f"{path}.{k} is null"
            _no_nulls(x, f"{path}.{k}")
    elif isinstance(v, list):
        for x in v:
            _no_nulls(x, path)


OPTIONAL = {"workflow", "workflow_id", "note"}  # only on entries that have one: a session in a workflow, a star with a note


def test_a_small_budget_yields_whole_entries_never_hollow_ones(tmp_path, monkeypatch):
    """A grant without window titles and a 260-character budget: fewer entries, each with every field the grant
    releases for it, the outline (apps, sessions) before texts, and the answer and receipt say they were cut short."""
    monkeypatch.delenv("MEMORYLAYER_POLICY", raising=False)
    text = (REPO_ROOT / "policy" / "policy.yaml").read_text().replace("        max_chars: 1200", "        max_chars: 260", 1)  # cursor's
    (tmp_path / "policy.yaml").write_text(text)
    rt = make_rt(tmp_path)
    tok = rt.clients.mint("cursor")  # coding_help: time, app and text only
    summary = rt.gate.activity_summary(tok, "coding_help")
    day = rt.gate.reconstruct_day(tok, "coding_help", "today")
    for out in (summary, day):
        assert out["truncated"] is True and receipt(rt, out)["budget"]["truncated"] is True
        _no_nulls(out)
        for path, entries in _entries(out):
            keys = set().union(*entries) - OPTIONAL
            assert all(keys <= set(e) for e in entries), (path, [keys - set(e) for e in entries])
        assert not any(k in json.dumps(out) for k in ('"window"', '"windows"', '"source"', '"speaker'))
    s = summary["summary"]
    assert len(s["apps"]) == 3 and len(s["sessions"]) == 9 and all(x["apps"] for x in s["sessions"])  # the whole outline
    assert s["key_texts"] and not s["snippets"]  # then texts, as far as the budget goes
    assert int(receipt(rt, summary)["budget"]["chars"].split("/")[0]) <= 260
    assert all(set(x) == {"minutes", "moments", "from", "to", "apps", "first"} and set(x["first"]) == {"text"} for x in day["items"])


def test_released_workflows_are_whole_entries_too(tmp_path, monkeypatch):
    """Workflow summaries, steps and procedure items, for a grant without window titles and a small budget."""
    monkeypatch.delenv("MEMORYLAYER_POLICY", raising=False)
    helper = HELPER.replace("allow_apps: [Google Chrome]", "allow_apps: [Google Chrome, Slack, Terminal]") \
                   .replace("allow_url_domains: [orbitpay.dev]", "allow_url_domains: [orbitpay.dev, stripe.com, github.com]") \
                   .replace("fields: [time, source, app, window, url, speaker, text]", "fields: [time, app, text]") \
                   .replace("max_chars: 20000", "max_chars: 700")
    (tmp_path / "policy.yaml").write_text((REPO_ROOT / "policy" / "policy.yaml").read_text() + helper)
    rt = make_rt(tmp_path)
    run_cycle(rt, [refund_payload, release_payload], tamper=False)
    review(rt)
    tok = rt.clients.mint("orbit_helper")
    found = rt.gate.find_workflows(tok, WF)
    wid = next(w["id"] for w in rt.catalog.workflows() if w["title"] == "Handle a refund request")
    full = rt.gate.get_workflow(tok, WF, wid)
    for out in (found, full):
        assert out["items"] and out["truncated"] is True and receipt(rt, out)["budget"]["truncated"] is True
        _no_nulls(out)
        for path, entries in _entries(out):
            keys = set().union(*entries) - OPTIONAL - {"quote_expired", "open_questions"}
            assert all(keys <= set(e) for e in entries), (path, [keys - set(e) for e in entries])
        assert int(receipt(rt, out)["budget"]["chars"].split("/")[0]) <= 700
    wf = full["items"][0]
    assert {"workflow", "trigger", "outcome", "description"} <= set(wf) and wf["steps"]  # never a step without its workflow's title
