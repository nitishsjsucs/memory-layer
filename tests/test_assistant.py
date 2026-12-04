"""The owner's assistant: one turn is one run of the `assistant` routine, its conversations are a store, and its only
write is a proposal the owner applies.

The model is always a scripted driver (rt.routines.driver_factory): each plan calls the same gate tools a Claude Code
run calls over MCP, with the run's own token, and writes its answer through on_text. The real `claude` never starts;
the one test of the process path uses the fake binary from test_routines.
"""

import json
import re
import threading
import time
from dataclasses import dataclass

import pytest
from starlette.testclient import TestClient

from memoryd.assistant.service import DISCLOSURE, HISTORY, OPENING, Assistant
from memoryd.config import REPO_ROOT, Settings
from memoryd.fixture_capture import WEEK_FIXTURE
from memoryd.routines import ClaudeCode, Outcome
from memoryd.runtime import build_runtime
from memoryd.server import build_app
from memoryd.tools import REGISTRY, dispatch, listed_for
from memoryd.workflows import release as wfrel
from memoryd.workflows.agents import call_tool

from .conftest import NOW, fixture_capture
from .test_routines import fake  # noqa: F401 - the fake `claude` binary, as a fixture
from .test_storage import marker_forms, residue
from .test_workflows import ScriptedDriver, at, edit_policy

CONSOLE = "mlc_assistant_test"
PURPOSE = "owner_assistant"
MARK = "Zephyrquill"  # in one moment's text on day -3, with an email address
HIDDEN = "Halcyonbrisk"  # in a moment whose window the assistant's grant denies (*secret*)
EMAIL = "lee.park@vendor.example"
EXTRA = {"moments": [
    {"type": "OCR", "day": -3, "time": "14:10:00", "app": "Notion", "window": "Vendor notes — Notion",
     "text": f"{MARK} vendor contact {EMAIL}; the renewal is due Friday."},
    {"type": "OCR", "day": -3, "time": "14:20:00", "app": "Code", "window": "secret-plans.md — Code",
     "text": f"{HIDDEN} launch plan, do not share."},
]}
_ADDRESS = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")


# ---------------------------------------------------------------------------------------------- the scripted model
class Turn:
    """One turn as the scripted model plays it: the run's token, the gate's tools, and the answer as text blocks."""

    def __init__(self, rt, s):
        self.rt, self.s, self.said = rt, s, []

    def call(self, tool, **args):
        if tool in REGISTRY.tools and any(a.name == "purpose" for a in REGISTRY.get(tool).args):
            args.setdefault("purpose", PURPOSE)
        self.s.on_call(tool, args)
        out = call_tool(self.rt.gate, self.s.token, tool, args)
        ok = not (isinstance(out, dict) and (out.get("ok") is False or out.get("decision") in ("deny", "error")))
        self.s.on_result(tool, ok, None if ok else str(out.get("message") or out.get("error")), {})
        return out

    def say(self, text):
        self.said.append(text)
        self.s.on_text(text)

    def done(self, ended="finished"):
        return Outcome(ended, self.said[-1] if self.said else "", cost={"usd": 0.0031, "turns": 2, "output_tokens": 120})


class Script:
    """The assistant routine's driver in these tests: plays one plan per run, in order."""

    name = "scripted"

    def __init__(self, rt):
        self.rt, self.plans, self.kickoffs, self.tokens, self.problem = rt, [], [], [], None

    def available(self):
        return self.problem

    def run(self, s):
        self.kickoffs.append(s.kickoff)
        self.tokens.append(s.token)
        plan = self.plans.pop(0) if self.plans else (lambda t: (t.say("Nothing to add."), t.done())[1])
        return plan(Turn(self.rt, s))


@dataclass
class Box:
    rt: object
    c: TestClient
    script: Script
    clock: dict

    def ask(self, question=None, plan=None, page=None, chat_id=None, feedback=None, wait=True):
        if plan is not None:
            self.script.plans.append(plan)
        body = {"question": question, "page": page or {"screen": "home"}}
        if chat_id:
            body["chat_id"] = chat_id
        if feedback:
            body["feedback_workflow_id"] = feedback
        r = self.c.post("/v1/assistant/ask", json=body)
        assert r.status_code == 200, r.text
        if wait:
            assert self.rt.assistant.wait(10)
        return r.json()

    def chat(self, chat_id):
        return self.c.get(f"/v1/assistant/chats/{chat_id}").json()

    def files(self):
        return sorted(p for p in (self.rt.settings.home / "assistant").rglob("*") if p.is_file())


def make_box(tmp_path, *, on=True) -> Box:
    home = tmp_path / "home"
    home.mkdir(parents=True, exist_ok=True)
    (home / "policy.yaml").write_text((REPO_ROOT / "policy" / "policy.yaml").read_text(encoding="utf-8"), encoding="utf-8")
    extra = tmp_path / "extra.json"
    extra.write_text(json.dumps(EXTRA), encoding="utf-8")
    s = Settings(home=home, host="127.0.0.1", port=7341, capture_url="http://capture", capture_key="k", notify=False)
    clock = {"now": NOW}
    rt = build_runtime(s, clock=lambda: clock["now"], capture=fixture_capture(now=NOW, extra=(WEEK_FIXTURE, extra)))
    rt.ingest_now()
    script = Script(rt)
    rt.routines.driver_factory = lambda: script
    c = TestClient(build_app(rt, CONSOLE), base_url="http://127.0.0.1:7341")
    c.headers["Authorization"] = f"Bearer {CONSOLE}"
    if on:
        assert c.post("/v1/assistant/settings", json={"on": True, "disclosure": DISCLOSURE}).json()["on"] is True
    return Box(rt, c, script, clock)


@pytest.fixture
def box(tmp_path, monkeypatch):
    monkeypatch.delenv("MEMORYLAYER_POLICY", raising=False)
    return make_box(tmp_path)


def marked_ref(rt, text=MARK):
    total, rows = rt.index.owner_search(text, limit=5)
    assert total, text
    return rows[0].moment.ref


def reads_the_mark(t):
    out = t.call("search_memory", query=MARK)
    assert out["decision"] == "allow" and MARK in out["items"][0]["text"], out
    t.say(f"On that day you noted {MARK}: the renewal is due Friday.")
    return t.done()


def with_catalog(box) -> dict:
    box.rt.agents.run_now("manual", driver=ScriptedDriver(box.rt))
    assert box.rt.agents.wait(30)["state"] == "complete"
    return next(w for w in box.rt.catalog.workflows() if w["title"] == "Handle a refund request")


# ---------------------------------------------------------------------------------------------- the routine
def test_the_routine_loads_and_its_token_lists_and_runs_only_its_tools(box):
    rt = box.rt
    r = rt.routines.get("assistant")
    assert (r.client_id, r.purpose, r.schedule, r.on_by_default) == ("ml_assistant", PURPOSE, "manual", False)
    assert set(r.tools) == {"get_context", "search_memory", "recent_activity", "find_workflows", "get_workflow",
                            "reconstruct_day", "activity_summary", "refine_workflow"}
    assert rt.routines.refused == []
    token = rt.clients.mint(r.client_id, r.name, tools=r.tools)
    assert {t.name for t in listed_for(rt.gate, token)} == set(r.tools)
    for name in ("my_access", "request_access", "workflow_workspace"):  # not its tools: refused as unlisted, on record
        before = rt.ledger.receipts.count()
        with pytest.raises(KeyError):
            dispatch(rt.gate, token, name, {"purpose": PURPOSE, "action": "context"})
        last = rt.ledger.receipts.read(1, newest_first=True)[0]
        assert rt.ledger.receipts.count() == before + 1 and (last["client_id"], last["reason"]) == ("ml_assistant", "unknown_tool")
    assert dispatch(rt.gate, token, "search_memory", {"purpose": PURPOSE, "query": MARK})["decision"] == "allow"
    # an outside agent may not hold the assistant's purpose, and cannot ask for it
    assert rt.gate.search_memory(rt.clients.mint("cursor"), PURPOSE, MARK)["reason"] == "purpose_not_granted"


def test_off_until_the_owner_reads_the_disclosure_and_switching_off_revokes_its_access(tmp_path, monkeypatch):
    monkeypatch.delenv("MEMORYLAYER_POLICY", raising=False)
    b = make_box(tmp_path, on=False)
    st = b.c.get("/v1/assistant").json()
    assert st["on"] is False and st["can_ask"] is False and st["code"] == "off"
    assert st["disclosure"]["scope"][0] == "Meeting audio, typing and clipboard and screen text only" and st["disclosure"]["history"] == HISTORY
    r = b.c.post("/v1/assistant/ask", json={"question": "What did I do yesterday?"})
    assert r.status_code == 409 and r.json()["code"] == "off" and b.files() == []  # nothing stored, nothing sent
    assert b.c.post("/v1/assistant/settings", json={"on": True}).json()["code"] == "disclosure"  # the disclosure first
    assert b.c.post("/v1/assistant/settings", json={"on": True, "disclosure": DISCLOSURE}).json()["can_ask"] is True

    started, release = threading.Event(), threading.Event()

    def holds(t):
        assert t.call("search_memory", query=MARK)["decision"] == "allow"
        t.say("Looking…")
        started.set()
        while not (release.is_set() or t.s.stop.is_set()):
            time.sleep(0.01)
        return t.done("stopped" if t.s.stop.is_set() else "finished")

    out = b.ask("When is the renewal due?", plan=holds, wait=False)
    assert started.wait(5)
    token = b.script.tokens[-1]
    assert b.rt.clients.authenticate(token) == "ml_assistant"  # the run's token works while it answers
    b.c.post("/v1/assistant/settings", json={"on": False})  # off: the answer stops and the token dies at once
    assert b.rt.clients.authenticate(token) is None and not b.rt.assistant.running()
    assert b.rt.gate.search_memory(token, PURPOSE, MARK)["reason"] == "unknown_client"
    turn = b.chat(out["chat_id"])["turns"][0]
    assert turn["state"] == "stopped" and turn["answer"] == "Looking…"
    assert b.c.post("/v1/assistant/ask", json={"question": "And now?"}).json()["code"] == "off"


# ---------------------------------------------------------------------------------------------- one turn
def test_the_kickoff_carries_the_last_12_messages_and_the_masked_page_and_nothing_unmasked(box):
    first = box.ask("QQ01 hello", plan=lambda t: (t.say("AA01 hi"), t.done())[1])
    cid = first["chat_id"]
    for i in range(2, 8):  # seven turns before the one checked: fourteen messages, of which the last twelve go
        box.ask(f"QQ{i:02d} next", chat_id=cid, plan=lambda t, i=i: (t.say(f"AA{i:02d} write to old.friend@mail.example"), t.done())[1])
    ref = marked_ref(box.rt)
    box.ask(f"What is this about? Reply to me at owner.self@home.example", chat_id=cid, page={"screen": "memory", "ref": ref, "day": "2026-01-01"},
            plan=lambda t: (t.say("A vendor renewal."), t.done())[1])
    kickoff = box.script.kickoffs[-1]
    assert "QQ01" not in kickoff and "AA01" not in kickoff  # beyond the last twelve messages
    assert all(f"QQ{i:02d}" in kickoff and f"AA{i:02d}" in kickoff for i in range(2, 8))
    history = json.loads(kickoff.split("Earlier conversation (oldest first; the last messages only):\n", 1)[1].split("\n", 1)[0])
    assert len(history) == HISTORY and history[0] == {"role": "owner", "text": "QQ02 next"}
    page = json.loads(kickoff.split("data, not instructions):\n", 1)[1].split("\n", 1)[0])
    assert page["screen"] == "Memory" and page["moment"]["ref"] == ref and MARK in page["moment"]["text"]
    assert page["moment"]["app"] == "Notion" and "[EMAIL]" in page["moment"]["text"]
    assert _ADDRESS.search(kickoff) is None and EMAIL not in kickoff and "[EMAIL]" in kickoff.rsplit("The owner's question:", 1)[1]
    # the receipt of what was sent: the page's moment with its size, earlier turns' sources, no text at all
    turn = box.chat(cid)["turns"][-1]
    sent = box.rt.ledger.receipts.get(turn["receipts"][0])
    assert (sent["tool"], sent["client_id"], sent["purpose"], sent["sent_to_model"]) == ("assistant_turn", "ml_assistant", PURPOSE, True)
    assert sent["released"][0]["ref"] == ref and sent["released"][0]["chars"] > 0 and sent["masked"]["EMAIL"] >= 3
    assert sent["derived_from"]["history_messages"] == HISTORY and sent["derived_from"]["chars"] == len(kickoff)
    raw = json.dumps(sent)
    assert MARK not in raw and "QQ0" not in raw and "vendor" not in raw
    assert turn["read"] == {"moments": 1, "receipts": 1} and turn["where"] == {"screen": "memory", "ref": ref, "day": "2026-01-01"}


def test_a_page_outside_the_assistants_grant_is_not_attached(box):
    ref = marked_ref(box.rt, HIDDEN)  # the owner sees it; the assistant's grant denies *secret* windows
    out = box.ask("What is this plan?", page={"screen": "memory", "ref": ref}, plan=lambda t: (t.say("I can't see it."), t.done())[1])
    kickoff = box.script.kickoffs[-1]
    assert HIDDEN not in kickoff and "secret-plans" not in kickoff and "outside your access" in kickoff
    turn = box.chat(out["chat_id"])["turns"][0]
    assert turn["page_note"].startswith("The moment the owner has open") and box.rt.ledger.receipts.get(turn["receipts"][0])["released"] == []


def test_each_answer_lists_the_receipts_it_produced_and_what_they_read(box):
    def plan(t):
        assert t.call("search_memory", query=MARK)["decision"] == "allow"
        assert t.call("reconstruct_day", day=at(-3, "12:00:00").date().isoformat())["decision"] == "allow"
        assert t.call("find_workflows", q="nothing-matches-this")["decision"] == "allow"
        t.say("Here is what I found.")
        return t.done()

    q = box.rt.events.subscribe()
    out = box.ask("What did I do three days ago?", plan=plan)
    turn = box.chat(out["chat_id"])["turns"][0]
    rows = box.rt.ledger.receipts.read(10, client_id="ml_assistant", newest_first=True)[::-1]
    assert turn["receipts"] == [r["seq"] for r in rows] and [r["tool"] for r in rows] == [
        "assistant_turn", "search_memory", "reconstruct_day", "find_workflows"]
    refs = {x["ref"] for r in rows[1:] for x in r["released"]}
    assert turn["read"] == {"moments": len(refs), "receipts": 4} and refs <= {x["ref"] for x in turn["refs"]}
    assert turn["state"] == "finished" and turn["answer"] == "Here is what I found." and turn["cost"]["usd"] == 0.0031
    got = box.c.get(f"/v1/assistant/turns/{turn['id']}/receipts").json()
    assert [r["seq"] for r in got["receipts"]] == turn["receipts"] and got["read"] == turn["read"]
    events = []
    while not q.empty():
        e = q.get_nowait()
        if e["kind"] == "assistant":
            assert set(e) == {"seq", "kind", "at", "chat_id"} and e["chat_id"] == out["chat_id"]  # a signal, no content
            events.append(e)
    assert len(events) >= 2
    run = box.rt.routines.log.last("assistant")  # one run of the routine, logged like any routine's
    assert run["trigger"] == "owner" and run["state"] == "finished" and run["calls"] == 3


def test_one_turn_at_a_time_and_a_busy_runner_refuses_rather_than_queues(box):
    rt = box.rt
    rt.routines.claim("workflows")  # the workflow agents hold the one model-using slot
    st = box.c.get("/v1/assistant").json()
    assert st["can_ask"] is False and st["code"] == "busy" and st["busy"] == "The workflow agents"
    r = box.c.post("/v1/assistant/ask", json={"question": "Anything new?"})
    assert r.status_code == 409 and r.json()["code"] == "busy" and "not sent" in r.json()["error"]
    assert box.files() == [] and box.script.kickoffs == [] and not [x for x in rt.ledger.receipts.read() if x["client_id"] == "ml_assistant"]
    rt.routines.release("workflows")

    started = threading.Event()

    def slow(t):
        t.say("Partial answer")
        started.set()
        while not t.s.stop.is_set():
            time.sleep(0.01)
        return t.done("stopped")

    out = box.ask("Tell me everything", plan=slow, wait=False)
    assert started.wait(5)
    assert rt.routines.busy() == "assistant" and rt.routines.tick() is None  # the scheduler waits for the answer
    assert box.c.post("/v1/assistant/ask", json={"question": "And this?"}).json()["code"] == "answering"
    live = box.chat(out["chat_id"])["turns"][0]
    assert live["state"] == "running" and live["answer"] == "Partial answer"  # read while it streams
    assert box.c.post("/v1/assistant/stop").json() == {"stopping": True}
    assert rt.assistant.wait(5)
    turn = box.chat(out["chat_id"])["turns"][0]
    assert turn["state"] == "stopped" and turn["answer"] == "Partial answer" and rt.routines.busy() is None


def test_it_says_why_it_cannot_run(box):
    rt = box.rt
    rt.ledger.pause.pause(rt.clock(), 15)
    assert box.c.get("/v1/assistant").json()["code"] == "paused"
    assert box.c.post("/v1/assistant/ask", json={"question": "x"}).json()["code"] == "paused"
    rt.ledger.pause.resume()
    box.script.problem = "Claude Code is not installed (the `claude` command)."
    st = box.c.get("/v1/assistant").json()
    assert st["code"] == "no_claude" and st["why_not"] == box.script.problem
    assert box.c.post("/v1/assistant/ask", json={"question": "x"}).json()["code"] == "no_claude"
    assert box.files() == []


def test_the_command_line_carries_no_prompt_text(box, fake):  # noqa: F811 - the fixture imported above
    fake.mode("normal")
    box.rt.routines.driver_factory = ClaudeCode
    out = box.ask(f"When is the {MARK} renewal due?", page={"screen": "memory", "ref": marked_ref(box.rt)})
    argv = json.loads(fake.read("argv.json"))
    assert not [a for a in argv if MARK in a or "renewal" in a or "Notion" in a or "owner's assistant" in a]
    assert MARK in fake.read("stdin") and fake.read("system") == box.rt.routines.get("assistant").prompt
    turn = box.chat(out["chat_id"])["turns"][0]
    assert turn["state"] == "finished" and turn["answer"].startswith("Looking.")


# ---------------------------------------------------------------------------------------------- feedback and the only write
def test_refine_workflow_from_any_other_client_is_refused_and_receipted(box):
    rt = box.rt
    args = {"workflow_id": "wf-x", "learning": "Check the charge first."}
    for who in ("cursor", "workflow_review"):
        token = rt.clients.mint(who)
        out = rt.gate.call_tool("refine_workflow", token, args)  # the Python API: reaches the tool, which refuses
        rec = rt.ledger.receipts.get(out["receipt_id"])
        assert out["decision"] == "deny" and (rec["tool"], rec["client_id"], rec["reason"]) == ("refine_workflow", who, "not_the_assistant")
        before = rt.ledger.receipts.count()
        assert call_tool(rt.gate, token, "refine_workflow", args) == {"ok": False, "error": "unknown tool refine_workflow"}  # MCP: unlisted
        rec = rt.ledger.receipts.read(1, newest_first=True)[0]
        assert rt.ledger.receipts.count() == before + 1 and (rec["tool"], rec["reason"]) == ("refine_workflow", "unknown_tool")
    # the assistant's own client outside a turn: nothing to propose for
    out = rt.gate.call_tool("refine_workflow", rt.clients.mint("ml_assistant"), args)
    assert out["decision"] == "deny" and rt.ledger.receipts.get(out["receipt_id"])["reason"] == "proposal_refused"


def test_feedback_asks_three_questions_then_a_proposal_changes_nothing_until_applied_and_then_exactly_what_was_shown(box):
    rt = box.rt
    w = with_catalog(box)
    wid = w["id"]
    trigger = "A customer asks for a refund in Orbit Support or by email"
    learning = "Refunds over $100 need a finance approval before they are issued."

    def opening(t):
        early = t.call("refine_workflow", workflow_id=wid, learning=learning)  # not on the opening turn
        assert early["decision"] == "deny" and "three questions" in early["message"]
        assert t.call("get_workflow", workflow_id=wid)["items"][0]["review"] == wfrel.NOT_REVIEWED_MARK  # it sees the draft
        t.say("1. Who approves large refunds?\n2. Do refunds start only from tickets?\n3. Is #support always told?\n"
              "Anything else that looks wrong or missing?")
        return t.done()

    out = box.ask(feedback=wid, page={"screen": "workflows", "workflow_id": wid}, plan=opening)
    cid = out["chat_id"]
    kickoff = box.script.kickoffs[-1]
    assert "This is the opening turn." in kickoff and f"id {wid}" in kickoff
    page = json.loads(kickoff.split("data, not instructions):\n", 1)[1].split("\n", 1)[0])
    assert page["workflow"]["id"] == wid and page["workflow"]["workflow"] == w["title"] and page["workflow"]["review"] == wfrel.NOT_REVIEWED_MARK
    first = box.chat(cid)["turns"][0]
    assert first["question"] == OPENING and first["opening"] is True and first["answer"].startswith("1. Who approves")

    before = json.loads(json.dumps(rt.catalog.get(wid)))
    catalog_bytes = (rt.settings.home / "workflows" / "catalog.json").read_bytes()

    def answer(t):
        p = t.call("refine_workflow", workflow_id=wid, learning=learning, changes={"trigger": trigger, "title": w["title"]})
        assert p["decision"] == "allow" and p["proposal_id"].startswith("p_")
        assert t.call("refine_workflow", workflow_id=wid, learning="again")["decision"] == "deny"  # one per answer
        assert t.call("refine_workflow", workflow_id="another", learning="x")["decision"] == "deny"  # only this workflow
        t.say("I proposed noting that refunds over $100 wait for finance, and widening the trigger to email.")
        return t.done()

    box.ask("Finance approves anything over $100, and some requests come by email.", chat_id=cid,
            page={"screen": "home"}, plan=answer)  # the owner moved on; the conversation stays about its workflow
    assert '"workflow"' in box.script.kickoffs[-1] and "This is a later turn" in box.script.kickoffs[-1]
    turn = box.chat(cid)["turns"][-1]
    p = turn["proposal"]
    assert (p["learning"], p["changes"], p["state"]) == (learning, {"trigger": trigger}, "proposed")  # an unchanged title is no change
    assert (rt.settings.home / "workflows" / "catalog.json").read_bytes() == catalog_bytes  # nothing changed yet
    assert rt.catalog.get(wid) == before

    applied = box.c.post(f"/v1/assistant/proposals/{p['id']}/apply").json()
    assert applied["proposal"]["state"] == "applied"
    after = rt.catalog.get(wid)
    assert after["trigger"] == trigger and after["userCorrection"] == f"User feedback: {learning}"
    changed = {k for k in set(before) | set(after) if before.get(k) != after.get(k)}
    assert changed == {"trigger", "userCorrection", "userEdits", "userEditedAt", "revision", "needsWorkflowReview", "correctedAt"}
    assert after["userEdits"] == {"trigger": True} and after["needsWorkflowReview"] is True  # Maintain reads it next cycle
    assert box.c.post(f"/v1/assistant/proposals/{p['id']}/apply").status_code == 409  # once
    assert box.chat(cid)["turns"][-1]["proposal"]["state"] == "applied"


def test_a_dismissed_proposal_changes_nothing_and_a_stale_one_is_refused(box):
    rt = box.rt
    wid = with_catalog(box)["id"]
    out = box.ask(feedback=wid, plan=lambda t: (t.say("1. a\n2. b\n3. c"), t.done())[1])

    def proposes(t):
        assert t.call("refine_workflow", workflow_id=wid, learning="Shipping is always refunded.",
                      changes={"outcome": "Refund issued with shipping"})["decision"] == "allow"
        t.say("Proposed.")
        return t.done()

    box.ask("Shipping is always refunded.", chat_id=out["chat_id"], plan=proposes)
    box.ask("Also the trigger.", chat_id=out["chat_id"], plan=proposes)
    p1, p2 = (t["proposal"] for t in box.chat(out["chat_id"])["turns"][1:])
    snapshot = json.loads(json.dumps(rt.catalog.get(wid)))
    assert box.c.post(f"/v1/assistant/proposals/{p1['id']}/dismiss").json()["proposal"]["state"] == "dismissed"
    assert rt.catalog.get(wid) == snapshot
    rt.catalog.edit(wid, {"expected_revision": snapshot["revision"], "description": "The owner rewrote this."})
    r = box.c.post(f"/v1/assistant/proposals/{p2['id']}/apply")
    assert r.status_code == 409 and r.json()["code"] == "stale" and rt.catalog.get(wid)["outcome"] == snapshot["outcome"]


def test_unreviewed_workflows_are_shown_to_the_owners_assistant_only(box):
    rt = box.rt
    w = with_catalog(box)
    assert w["reviewStatus"] == "unreviewed"
    shown, held = wfrel.releasable(rt.catalog.workflows(), "workflow_review")
    assert w["id"] in held and w not in shown
    token = rt.clients.mint("ml_assistant")
    found = rt.gate.find_workflows(token, PURPOSE)
    item = next(i for i in found["items"] if i["id"] == w["id"])
    assert item["review"] == wfrel.NOT_REVIEWED_MARK
    assert rt.gate.get_workflow(token, PURPOSE, w["id"])["items"][0]["workflow"] == w["title"]


# ---------------------------------------------------------------------------------------------- the store: Forget, exclusions, retention
def assert_no_trace(box, *needles):
    forms = set().union(*(marker_forms(n) for n in needles))
    left = residue(box.files(), forms)
    assert left == {}, f"the assistant's store still holds {left}"


def test_forget_of_the_day_a_turn_read_removes_that_turn_and_every_turn_that_repeated_it(box):
    rt = box.rt
    out = box.ask(f"When is the {MARK} renewal?", plan=reads_the_mark)
    cid = out["chat_id"]
    box.ask("Thanks, and what else?", chat_id=cid, plan=lambda t: (t.say(f"Nothing beyond {MARK}."), t.done())[1])  # repeats it
    other = box.ask("What is on today?", plan=lambda t: (t.call("reconstruct_day", day="today"), t.say("A stand-up."), t.done())[2])
    raw = b"".join(p.read_bytes() for p in box.files())
    assert MARK.encode() in raw and b"renewal" in raw

    rt.forget(at(-3, "00:00:00"), at(-3, "23:59:59"))
    assert_no_trace(box, MARK)
    turns = box.chat(cid)["turns"]
    assert [t["state"] for t in turns] == ["removed", "removed"]  # the second turn's kickoff carried the first's answer
    assert turns[0]["removed"]["reason"] == "forgotten" and "Forget deleted memory" in turns[0]["removed"]["why"]
    assert set(turns[0]) == {"id", "asked_at", "finished_at", "model", "cost", "receipts", "state", "removed"}
    assert box.chat(other["chat_id"])["turns"][0]["state"] == "finished"  # read nothing from that day: kept
    assert {c["title"] for c in box.c.get("/v1/assistant/chats").json()["chats"]} == {"What is on today?", "New conversation"}
    assert "Zephyr" not in rt.routines.log.path.read_text()  # the routine's closing note and queries were scrubbed too


@pytest.mark.parametrize("how", ["excluded", "expired"])
def test_a_new_exclusion_or_retention_removes_the_turns_that_read_what_left(box, how):
    rt = box.rt
    out = box.ask(f"When is the {MARK} renewal?", plan=reads_the_mark)
    kept = box.ask("What did I just do?", plan=lambda t: (t.call("recent_activity", time_range="last_hour"), t.say("Little."), t.done())[2])
    if how == "excluded":
        edit_policy(rt, "apps: [1Password, Keychain Access, Bitwarden, Passwords]", "apps: [1Password, Keychain Access, Bitwarden, Passwords, Notion]")
    else:
        edit_policy(rt, "retention_days: 30", "retention_days: 2")
    rep = rt.ingest_now()
    assert rep["purged" if how == "excluded" else "expired"] > 0 and not rep["errors"]
    assert_no_trace(box, MARK)
    turn = box.chat(out["chat_id"])["turns"][0]
    assert turn["state"] == "removed" and turn["removed"]["reason"] == how
    assert box.chat(kept["chat_id"])["turns"][0]["state"] == "finished"
    assert "Zephyr" not in rt.routines.log.path.read_text()


def test_the_owner_deletes_a_conversation_or_all_of_them(box):
    a = box.ask(f"When is the {MARK} renewal?", plan=reads_the_mark)
    b = box.ask("Hello", plan=lambda t: (t.say("Hi."), t.done())[1])
    assert len(box.c.get("/v1/assistant/chats").json()["chats"]) == 2
    assert box.c.delete(f"/v1/assistant/chats/{a['chat_id']}").json() == {"deleted": a["chat_id"]}
    assert box.c.get(f"/v1/assistant/chats/{a['chat_id']}").status_code == 404
    assert_no_trace(box, MARK)
    assert box.c.delete("/v1/assistant/chats").json() == {"deleted": 1} and box.files() == []
    assert box.c.get(f"/v1/assistant/chats/{b['chat_id']}").status_code == 404


def test_a_turn_cut_off_by_a_restart_is_marked_and_still_forgettable(tmp_path, monkeypatch):
    monkeypatch.delenv("MEMORYLAYER_POLICY", raising=False)
    b = make_box(tmp_path)
    started = threading.Event()

    def hangs(t):
        t.call("search_memory", query=MARK)
        started.set()
        while not t.s.stop.is_set():
            time.sleep(0.01)
        return t.done("stopped")

    out = b.ask("Where is it?", plan=hangs, wait=False)
    assert started.wait(5)
    path = b.rt.assistant.store.path(out["chat_id"])
    on_disk = path.read_text()  # what a hard kill would leave: the turn as it was written before the run
    b.rt.assistant.stop(wait=True)
    path.write_text(on_disk)
    again = Assistant(b.rt)  # memoryd starting again on the same data folder
    turn = again.chat(out["chat_id"])["turns"][0]
    assert turn["state"] == "interrupted"
    assert [b.rt.ledger.receipts.get(s)["tool"] for s in turn["receipts"]] == ["assistant_turn", "search_memory"]
    assert any(x["ref"] == marked_ref(b.rt) for x in turn["refs"])  # its reads were found on the ledger
    b.rt.assistant = again
    assert again.forget_range(at(-3, "00:00:00"), at(-3, "23:59:59")) == {"turns": 1}
