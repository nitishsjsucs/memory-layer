"""Memory Layer's workflow agents on the sample week: the shared workspace, the server's evidence checks, the catalog,
what other agents may see of it, the owner's edits, and recording and replaying a run.

The agents here are scripted (no model): each role calls the same gate tools a Claude Code agent calls over MCP, with
payloads built only from what those tools returned.
"""

import copy
import json
import os
import re
from datetime import timedelta

import pytest
from starlette.testclient import TestClient

from memoryd.config import REPO_ROOT, Settings
from memoryd.db import iso
from memoryd.fixture_capture import WEEK_FIXTURE
from memoryd.runtime import build_runtime
from memoryd.server import build_app
from memoryd.workflows import workspace as wsm
from memoryd.workflows.activity import sessions
from memoryd.routines import Outcome
from memoryd.workflows.agents import NAMES, ReplayDriver, call_tool, client_id, load_recording, returned_ids, task_of
from memoryd.workflows.evidence import contains_quote
from memoryd.workflows.catalog import WorkflowCatalog
from memoryd.workflows.release import NOT_REVIEWED_NOTE, PARTIAL_NOTE

from .conftest import NOW, fixture_capture

WF = "workflow_mapping"


def make_rt(home, now=NOW):
    s = Settings(home=home, host="127.0.0.1", port=7341, capture_url="http://capture", capture_key="k", notify=False)
    rt = build_runtime(s, clock=lambda: now, capture=fixture_capture(now=now, extra=(WEEK_FIXTURE,)))
    rt.ingest_now()
    return rt


@pytest.fixture
def rt(tmp_path, monkeypatch):
    monkeypatch.delenv("MEMORYLAYER_POLICY", raising=False)
    return make_rt(tmp_path)


def at(day: int, hms: str, now=NOW):
    h, m, s = (int(x) for x in hms.split(":"))
    return (now.astimezone() + timedelta(days=day)).replace(hour=h, minute=m, second=s, microsecond=0)


class Agent:
    """One scripted workflow agent: its own client, the gate's tools, nothing else."""

    def __init__(self, rt, task, call=None, tok=None):
        self.rt, self.task = rt, task
        self.tok = tok or rt.clients.mint(client_id(task), NAMES[task])
        self.call = call or (lambda tool, args: call_tool(rt.gate, self.tok, tool, args))

    def ws(self, action, **kw):
        return self.call("workflow_workspace", {"action": action, **kw})

    def ctx(self, **kw):
        return self.ws("context", **kw)

    def moment(self, day, hms):
        """The moment captured at exactly that local time, as the gate releases it to this agent."""
        out = self.call("recent_activity", {"purpose": WF, "start": iso(at(day, hms, self.rt.clock())), "limit": 1})
        item = out["items"][0]
        assert item["time"] == iso(at(day, hms, self.rt.clock()))
        return item


def cite(item, quote):
    assert contains_quote(item["text"], quote), (item["text"], quote)
    return {"timestamp": item["time"], "app": item["app"], "quote": quote}


def ev(*items):
    return [{"timestamp": i["time"], "app": i["app"]} for i in items]


REFUND_RUNS = [(-4, 9, 40, "ORD-20911", "#4801", "$64.00"), (-2, 10, 20, "ORD-20958", "#4812", "$48.50"),
               (-1, 11, 45, "ORD-20977", "#4820", "$212.00")]


def refund_payload(a: Agent) -> dict:
    runs = [[a.moment(d, f"{h:02d}:{m + i:02d}:00") for i in range(6)] for d, h, m, *_ in REFUND_RUNS]
    r1, r3, r4 = runs
    _, _, _, order, ticket, amount = REFUND_RUNS[0]
    stages = [
        {"name": "Read the refund request", "description": "Open the support ticket and note the order and the reason.", "confidence": 85,
         "apps": ["Google Chrome"], "evidence": ev(r1[0], r3[0], r4[0]),
         "procedure": [{"kind": "input", "text": "The ticket names the order and why the customer wants a refund",
                        **cite(r1[0], f"asks for a refund of order {order} (arrived damaged)")}]},
        {"name": "Check the order against the charge", "description": "Compare the order total with the card charge before refunding.",
         "confidence": 85, "apps": ["Google Chrome"], "evidence": ev(r1[1], r1[2], r3[1], r4[2]),
         "procedure": [{"kind": "check", "text": "Open the order and note its total", **cite(r1[1], f"order total {amount}")},
                       {"kind": "check", "text": "Confirm the card charge matches the order total",
                        **cite(r1[2], f"Charge for {order} · {amount} · succeeded")}]},
        {"name": "Issue the refund", "description": "Refund the order total to the card in the payments dashboard.", "confidence": 85,
         "apps": ["Google Chrome"], "evidence": ev(r1[3], r3[3], r4[3]),
         "procedure": [{"kind": "action", "text": "Refund the order total to the card", **cite(r1[3], f"Refund issued for {order}")}]},
        {"name": "Tell the customer and log it", "description": "Reply on the ticket, then post the refund in #support.", "confidence": 85,
         "apps": ["Google Chrome", "Slack"], "evidence": ev(r1[4], r1[5], r3[5], r4[5]),
         "procedure": [{"kind": "output", "text": "Reply on the ticket with the amount and when it shows",
                        **cite(r1[4], f"we refunded {amount} for order {order}")},
                       {"kind": "output", "text": "Post the refund in #support", **cite(r1[5], f"refunded {order} ({amount}) for ticket {ticket}")}]},
    ]
    return {
        "id": None, "title": "Handle a refund request", "confidence": 85,
        "description": "Refund a customer's order from a support ticket after checking the charge, then tell them and log it.",
        "trigger": "A customer opens a refund ticket in Orbit Support", "outcome": "The refund is issued, the customer told and #support updated",
        "apps": ["Google Chrome", "Slack"], "teams": ["Support"], "handoffs": ["Finance approves refunds when the charge differs"],
        "variations": ["When the card charge differs from the order total, ask #finance which amount to refund first."],
        "openQuestions": ["Do partial refunds always keep shipping?"],
        "stages": stages, "captureSequence": ev(r1[0], r1[2], r1[3], r1[5]),
        "timingRuns": [{"start": cite(r[0], "asks for a refund of order"), "end": cite(r[5], "You: refunded"),
                        "summary": f"Ticket {t} from request to the #support note"} for r, (*_, t, _a) in zip(runs, REFUND_RUNS)],
        "bottlenecks": [{"label": "Waiting for finance approval", "stage": "Issue the refund", "type": "waiting", "control": "external",
                         "controlReason": "Finance decides refunds that differ from the order total",
                         "detail": "A charge that differs from the order total waits on #finance", "confidence": 60}],
    }


RELEASE_RUNS = [(-4, 11, 30, "v1.4.7"), (-1, 16, 10, "v1.4.9")]


def release_payload(a: Agent) -> dict:
    runs = [[a.moment(d, f"{h:02d}:{m + i:02d}:00") for i in (0, 2, 4, 6, 7)] for d, h, m, _ in RELEASE_RUNS]
    r1, r2 = runs
    v = RELEASE_RUNS[0][3]
    return {
        "id": None, "title": "Ship a hotfix release", "confidence": 80,
        "description": "Tag a merged pull request, wait for the release build, roll it out and announce it.",
        "trigger": "A fix is merged into main", "outcome": "The release is live in prod and announced in #releases",
        "stages": [
            {"name": "Tag the release", "description": "Tag main after the merge and push the tag.", "evidence": ev(r1[0], r1[1], r2[1]),
             "procedure": [{"kind": "action", "text": "Push a version tag", **cite(r1[1], f"git tag {v} && git push origin {v}")}]},
            {"name": "Wait for the release build", "description": "Watch the release run until tests pass and the image is published.",
             "evidence": ev(r1[2], r2[2]), "procedure": [{"kind": "check", "text": "Build and tests pass", **cite(r1[2], "build ✓ · tests ✓")}]},
            {"name": "Roll out and announce", "description": "Check the rollout in prod, then post in #releases.", "evidence": ev(r1[3], r1[4], r2[4]),
             "procedure": [{"kind": "check", "text": "The rollout finished", **cite(r1[3], "deployment successfully rolled out")},
                           {"kind": "output", "text": "Announce the release in #releases", **cite(r1[4], f"shipped {v} to prod")}]},
        ],
        "captureSequence": ev(r1[1], r1[2], r1[4]),
    }


def run_cycle(rt, payloads, *, call_for=None, tamper=True):
    """One full discovery cycle with scripted agents. Returns (draft ids, the first publish refusal)."""
    agents = {t: Agent(rt, t, call_for(t) if call_for else None) for t in wsm.TASKS}
    d, m, dp, rv = (agents[t] for t in ("discover", "maintain", "deepen", "review"))
    assert d.ws("start")["ok"]
    c = d.ctx()
    overview = d.call("activity_summary", {"purpose": WF})["summary"]
    assert overview["total_moments"] > 40 and overview["sessions"]
    drafts = []
    rev = c["revision"]
    for build in payloads:
        out = d.ws("propose", expected_revision=rev, assignee="deepen", payload={"title": build.__name__, "researchNotes": "three runs"},
                   note="Seen on several days with the same order of steps.")
        assert out["ok"], out
        drafts.append(out["draft_id"])
        rev = out["revision"]
    assert d.ws("finish", expected_revision=rev, note="Proposed every repeated candidate.")["ok"]
    c = m.ctx()
    assert m.ws("finish", expected_revision=c["revision"], note="No saved workflows to maintain yet.")["ok"]
    for draft, build in zip(drafts, payloads):
        c = dp.ctx(draft_id=draft)
        out = dp.ws("handoff", expected_revision=c["revision"], draft_id=draft, assignee="review", payload=build(dp),
                    note="Recovered the procedure from each run in full.")
        assert out["ok"], out
    refusal = None
    for draft in drafts:
        c = rv.ctx(draft_id=draft)
        if tamper and refusal is None:
            bad = copy.deepcopy(c["draft"]["payload"])
            bad["stages"][0]["procedure"][0]["quote"] += " (verified)"
            refusal = rv.ws("publish", expected_revision=c["revision"], catalog_revision=c["catalogRevision"], draft_id=draft, payload=bad,
                            note="Checked every source.")
            assert refusal["ok"] is False
            c = rv.ctx(draft_id=draft)
        out = rv.ws("publish", expected_revision=c["revision"], catalog_revision=c["catalogRevision"], draft_id=draft,
                    note="Every quote and step checked against its source.")
        assert out["ok"], out
    c = rv.ctx()
    out = rv.ws("finish", expected_revision=c["revision"], catalog_revision=c["catalogRevision"], note="Reviewed every draft.")
    assert out["ok"], out
    return drafts, refusal


TOKENS: dict = {}


# ---------------------------------------------------------------------------------------------- the cycle
def test_agents_map_verify_and_publish_a_workflow(rt):
    drafts, refusal = run_cycle(rt, [refund_payload])
    # a made-up quote is refused, the reason is kept on the draft, and nothing is saved
    assert "retained 0 of 1" in refusal["error"]
    ws = rt.catalog.workspace()
    draft = ws["drafts"][drafts[0]]
    assert draft["status"] == "published" and "retained 0 of 1" in draft["rejections"][0]["reason"]
    assert [h["agent"] for h in draft["history"]] == ["discover", "deepen", "review"]
    assert ws["cycle"]["status"] == "complete" and ws["cycle"]["changes"] == {"created": 1, "updated": 0}
    cat = rt.catalog.read()
    assert cat["checkedThrough"] == ws["cycle"]["end"]
    [w] = rt.catalog.workflows()
    assert w["title"] == "Handle a refund request" and w["quality"]["grade"] == "strong"
    assert w["frequency"] == "Observed on 3 captured days" and w["evidenceStatus"] == "supported-steps"
    assert [len(s["procedure"]) for s in w["stages"]] == [1, 2, 1, 2] and len(w["captureSequence"]) == 4
    assert w["timing"]["sampleCount"] == 3 and w["timing"]["averageMinutes"] == 5.0
    assert w["bottlenecks"][0]["stage"] == "Issue the refund"
    # every citation resolved to a real moment; the catalog keeps references and verified quotes, never the moment's
    # text or window title (the email in the ticket never reached it), and renders them for the owner from the index
    assert all(p["ref"] for s in w["stages"] for p in s["procedure"])
    stored = rt.catalog.path.read_text()
    assert "@" not in stored and '"window"' not in stored and "Order ORD-20911 — Orbit Admin" not in stored
    assert "Dana Kim" not in stored and "pending to card" not in stored  # text no quote used: it stays in the index
    assert all(set(e) == {"timestamp", "app", "source", "ref"} for st in w["stages"] for e in st["evidence"])
    shown = rt.catalog.owner_record(w)["stages"][0]["evidence"][0]
    assert shown["window"] == "Refund request #4801 — Orbit Support" and "ORD-20911" in shown["detail"]
    # every agent read and write is receipted under the agent's own client
    rs = [r for r in rt.gate.receipts.read() if r["client_id"].startswith("workflow_")]
    assert {r["client_id"] for r in rs} == {client_id(t) for t in wsm.TASKS}
    pub = [r for r in rs if r.get("action") == "publish"]
    assert [r["decision"] for r in pub] == ["error", "allow"] and pub[1]["derived_from"]["verified_references"] > 10
    assert all(r["purpose"] == WF for r in rs)


def test_the_sandbox_shows_a_tampered_quote_refused(rt):
    run_cycle(rt, [refund_payload], tamper=False)
    before = rt.catalog.read()["revision"]
    out = rt.demo_verify_tampered()
    assert out["original"] is None and out["changed"]["to"] != out["changed"]["from"]
    assert "retained 1 of 2" in out["tampered"] and rt.catalog.read()["revision"] == before


def test_publish_refuses_what_the_sources_do_not_say(rt):
    a = Agent(rt, "review")
    good = refund_payload(Agent(rt, "deepen"))

    def refused(change) -> str:
        p = copy.deepcopy(good)
        change(p)
        from memoryd.workflows.evidence import EvidenceError, Resolver, normalize_workflow

        res = rt.gate.resolve(client_id("review"), WF, rt.gate.policy())
        lo, hi = rt.gate.window(res.grant, None)
        try:
            n = normalize_workflow(p, Resolver(rt.index, res.grant, lo, hi))
            wsm.validate_publication(p, n)
        except (EvidenceError, wsm.WorkspaceError) as e:
            return str(e)
        return ""

    assert a.tok
    assert refused(lambda p: None) == ""
    # a second off, another app, or a quote the moment does not contain
    assert "retained 0 of 1" in refused(lambda p: p["stages"][2]["procedure"][0].update(timestamp=iso(at(-4, "09:43:01"))))
    assert "retained 0 of 1" in refused(lambda p: p["stages"][2]["procedure"][0].update(app="Slack"))
    # the unmasked email is not in the text the agent may see, so it can never be quoted into the catalog
    assert "retained 0 of 1" in refused(lambda p: p["stages"][0]["procedure"][0].update(quote="dana.kim@lumen-coffee.example"))
    assert "two described stages" in refused(lambda p: p.update(stages=p["stages"][:1]))
    assert "description must be" in refused(lambda p: p.update(description=" "))
    assert "must finish after it starts" in refused(lambda p: p["timingRuns"][0].update(end=p["timingRuns"][0]["start"]))
    assert "overlap" in refused(lambda p: p["timingRuns"].append(copy.deepcopy(p["timingRuns"][0])))


def test_the_workspace_enforces_roles_revisions_and_notes(rt):
    d, dp, rv = Agent(rt, "discover"), Agent(rt, "deepen"), Agent(rt, "review")
    assert "Start or resume" in d.ws("propose", expected_revision=0, assignee="deepen", payload={}, note="x")["error"]
    rev = d.ws("start")["revision"]
    assert "expected_revision is required" in d.ws("propose", assignee="deepen", payload={}, note="x")["error"]
    assert "Workspace changed" in d.ws("propose", expected_revision=rev + 5, assignee="deepen", payload={}, note="x")["error"]
    assert "note" in d.ws("propose", expected_revision=rev, assignee="deepen", payload={}, note=" ")["error"]
    assert "cannot propose" in dp.ws("propose", expected_revision=rev, assignee="review", payload={}, note="x")["error"]
    assert "cannot start" in rv.ws("start")["error"]
    out = d.ws("propose", expected_revision=rev, assignee="deepen", payload={"title": "x"}, note="seen twice")
    # only the assigned agent may change a draft, and review cannot close the cycle while work is open
    assert "Only the assigned agent" in rv.ws("handoff", expected_revision=out["revision"], draft_id=out["draft_id"], assignee="review",
                                              payload={"title": "y"}, note="x")["error"]
    c = rv.ctx()
    assert "still incomplete" in rv.ws("finish", expected_revision=c["revision"], catalog_revision=c["catalogRevision"], note="done")["error"]
    # an outside agent is refused, with a receipt
    cursor = rt.clients.mint("cursor")
    out = rt.gate.workflow_workspace(cursor, "context")
    assert out["ok"] is False and rt.gate.receipts.read()[-1]["reason"] == "not_a_workflow_agent"


# ---------------------------------------------------------------------------------------------- what other agents see
@pytest.fixture
def published(rt):
    run_cycle(rt, [refund_payload, release_payload], tamper=False)
    TOKENS.clear()
    TOKENS.update(cursor=rt.clients.mint("cursor"), claude_desktop=rt.clients.mint("claude_desktop"))
    return rt


def review(rt, title: str | None = None) -> None:
    """The owner marks workflows reviewed in the console: only then are they shared with outside agents."""
    for w in rt.catalog.workflows():
        if title is None or w["title"] == title:
            rt.catalog.edit(w["id"], {"review_status": "reviewed", "expected_revision": w["revision"]})


def test_unreviewed_workflows_are_withheld_and_the_reason_is_receipted(published):
    rt, g, tok = published, published.gate, TOKENS["claude_desktop"]
    c = g.request_access(tok, WF, "To map your work")
    rt.ledger.consent.approve(c["consent_id"], "1h", rt.clock())
    out = g.find_workflows(tok, WF)
    assert out["decision"] == "allow" and out["items"] == [] and out["note"] == NOT_REVIEWED_NOTE
    r = g.receipts.read()[-1]
    assert r["withheld"]["by_reason"] == {"not_reviewed": 2} and r["released"] == []
    wid = next(w["id"] for w in rt.catalog.workflows() if w["title"] == "Handle a refund request")
    one = g.get_workflow(tok, WF, wid)  # the same answer as an unknown id: an unreviewed workflow is never confirmed
    assert one["items"] == [] and one["note"] == g.get_workflow(tok, WF, "wf-nope")["note"]
    r = g.receipts.read()[-2]
    assert r["tool"] == "get_workflow" and r["withheld"]["by_reason"] == {"not_reviewed": 1}
    day = g.reconstruct_day(tok, WF, "yesterday")
    r = g.receipts.read()[-1]  # withheld counts moments here, so the held-back workflows are counted apart
    assert not any(s.get("workflow") for s in day["items"]) and r["derived_from"]["workflows_not_reviewed"] == 2
    assert "not_reviewed" not in r["withheld"]["by_reason"]
    blob = json.dumps(g.receipts.read()[-4:])
    assert "Handle a refund request" not in blob and "Ship a hotfix release" not in blob  # never named, even on receipts
    # one reviewed, one not: only the reviewed one is shared
    review(rt, "Ship a hotfix release")
    out = g.find_workflows(tok, WF)
    assert [w["workflow"] for w in out["items"]] == ["Ship a hotfix release"]
    assert g.receipts.read()[-1]["withheld"]["by_reason"] == {"not_reviewed": 1}
    # Memory Layer's own workflow agents still read every workflow, reviewed or not
    assert {w["title"] for w in Agent(rt, "maintain").ctx()["workflows"]} == {"Handle a refund request", "Ship a hotfix release"}


def test_an_approved_agent_gets_the_verified_workflow_in_full(published):
    rt, g, tok = published, published.gate, TOKENS["claude_desktop"]
    review(rt)
    first = g.find_workflows(tok, WF)
    assert first["decision"] == "consent_pending" and first["items"] == []
    rt.ledger.consent.approve(first["consent_id"], "1h", rt.clock())
    out = g.find_workflows(tok, WF)
    assert out["decision"] == "allow" and [w["workflow"] for w in out["items"]] == ["Handle a refund request", "Ship a hotfix release"]
    refund = out["items"][0]
    assert refund["quality"] == "strong" and refund["typical_minutes"] == 5.0 and len(refund["steps"]) == 4
    assert g.find_workflows(tok, WF, q="hotfix")["items"][0]["workflow"] == "Ship a hotfix release"
    full = g.get_workflow(tok, WF, refund["id"])
    [w] = full["items"]
    assert [len(s["procedure"]) for s in w["steps"]] == [1, 2, 1, 2]
    assert w["steps"][2]["procedure"][0] == {"kind": "action", "detail": "Refund the order total to the card",
                                             "quote": "Refund issued for ORD-20911", "time": iso(at(-4, "09:43:00")), "app": "Google Chrome"}
    assert w["timing"]["basis"].startswith("elapsed time") and len(w["timing"]["runs"]) == 3 and w["variations"]
    r = g.receipts.read()[-1]
    assert r["tool"] == "get_workflow" and r["decision"] == "allow" and r["grant"].startswith("consent:")
    assert r["released"] and all(set(x) == {"ref", "ts", "chars"} for x in r["released"])
    nope = g.get_workflow(tok, WF, "nope")
    assert nope["items"] == [] and "find_workflows" in nope["note"]


def test_the_scope_shapes_what_an_outside_agent_sees(published):
    """Cursor's coding grant has no Slack and no support or payment sites: no refund workflow at all, and only the
    release steps it could have read itself, without the title the agents wrote from moments it may not see."""
    review(published)
    out = published.gate.find_workflows(TOKENS["cursor"], "coding_help")
    assert out["decision"] == "allow" and len(out["items"]) == 1
    w = out["items"][0]
    assert w["partial"] is True and w["note"] == PARTIAL_NOTE and "workflow" not in w and "trigger" not in w
    assert [s["name"] for s in w["steps"]] == ["Tag the release", "Wait for the release build"] and w["steps_withheld"] == 1
    blob = json.dumps(out)
    assert "orbitpay" not in blob and "refund" not in blob.lower() and "#releases" not in blob
    r = published.gate.receipts.read()[-1]
    assert r["derived_from"]["workflows"] == 2
    released = published.index.moments_by_refs({x["ref"] for x in r["released"]})
    assert released and {m.app for m in released.values()} <= {"Terminal", "Code", "Google Chrome"}  # the visible steps' moments


def test_reconstruct_day_names_sessions_by_their_workflow(published):
    rt, g, tok = published, published.gate, TOKENS["claude_desktop"]
    review(rt)
    c = g.request_access(tok, WF, "To map how you handle refunds")
    rt.ledger.consent.approve(c["consent_id"], "1h", rt.clock())
    out = g.reconstruct_day(tok, WF, "yesterday")
    assert out["decision"] == "allow"
    named = [s.get("workflow") for s in out["items"] if s.get("workflow")]
    assert named == ["Handle a refund request", "Ship a hotfix release"]


def test_archived_workflows_are_never_released(published):
    rt, g, tok = published, published.gate, TOKENS["claude_desktop"]
    review(rt)
    c = g.request_access(tok, WF, "To map your work")
    rt.ledger.consent.approve(c["consent_id"], "1h", rt.clock())
    wid = next(w["id"] for w in rt.catalog.workflows() if w["title"] == "Ship a hotfix release")
    rt.catalog.edit(wid, {"archived": True, "expected_revision": rt.catalog.get(wid)["revision"]})
    assert [w["workflow"] for w in g.find_workflows(tok, WF)["items"]] == ["Handle a refund request"]
    assert g.get_workflow(tok, WF, wid)["items"] == []


# ---------------------------------------------------------------------------------------------- the owner
def test_owner_edits_survive_the_agents_and_answers_reach_agents(published):
    rt = published
    wid = next(w["id"] for w in rt.catalog.workflows() if w["title"] == "Handle a refund request")
    rt.catalog.edit(wid, {"title": "Refund a customer order", "review_status": "reviewed", "expected_revision": 1})
    q = rt.catalog.get(wid)["openQuestions"][0]
    rt.catalog.correct(wid, "Refunds over $200 need a second look.", [{"question": q, "answer": "Yes, unless it arrived damaged."}])
    w = rt.catalog.get(wid)
    assert w["title"] == "Refund a customer order" and "title" in w["userEdits"]
    assert "Refunds over $200" in w["userCorrection"] and "Yes, unless it arrived damaged." in w["userCorrection"]
    assert len(rt.catalog.versions(wid)) == 1
    # the agents' next publication of the same job keeps the owner's title and correction
    later = {"now": rt.clock() + timedelta(hours=2)}
    rt.clock = rt.gate.clock = rt.catalog.clock = lambda: later["now"]
    d = Agent(rt, "discover")
    assert d.ws("start")["ok"]
    m = Agent(rt, "maintain")
    c = m.ctx(workflow_id=wid)
    assert c["workflow"]["userCorrection"]  # maintain sees the owner's notes
    p = refund_payload(Agent(rt, "deepen"))
    p["id"] = wid
    p["title"] = "Process a refund ticket"
    out = m.ws("propose", expected_revision=c["revision"], assignee="review", payload=p, note="Same job: the owner answered the open question.")
    assert out["ok"], out
    c = Agent(rt, "review").ctx(draft_id=out["draft_id"])
    r = Agent(rt, "review").ws("publish", expected_revision=c["revision"], catalog_revision=c["catalogRevision"], draft_id=out["draft_id"],
                               note="Rechecked the sources.")
    assert r["ok"] and r["changes"] == {"created": 0, "updated": 1}
    w = rt.catalog.get(wid)
    assert w["title"] == "Refund a customer order" and "Refunds over $200" in w["userCorrection"] and w["revision"] >= 2
    assert [v["by"] for v in rt.catalog.versions(wid)][-2:] == ["owner", "agent"] or len(rt.catalog.versions(wid)) == 2
    # nothing the owner reviewed changed (the agent's new title gave way to the owner's), so it stays reviewed
    assert w["reviewStatus"] == "reviewed" and "reviewReset" not in w


def republish(rt, wid: str, change=lambda p: None) -> dict:
    """A later cycle: Maintain proposes the same job again (with `change` applied) and Review publishes it."""
    later = rt.clock() + timedelta(hours=2)
    rt.clock = rt.gate.clock = rt.catalog.clock = lambda: later
    assert Agent(rt, "discover").ws("start")["ok"]
    m = Agent(rt, "maintain")
    c = m.ctx(workflow_id=wid)
    p = refund_payload(Agent(rt, "deepen"))
    p["id"] = wid
    change(p)
    out = m.ws("propose", expected_revision=c["revision"], assignee="review", payload=p, note="Same job, checked again.")
    rv = Agent(rt, "review")
    c = rv.ctx(draft_id=out["draft_id"])
    r = rv.ws("publish", expected_revision=c["revision"], catalog_revision=c["catalogRevision"], draft_id=out["draft_id"], note="Rechecked.")
    assert r["ok"], r
    return rt.catalog.get(wid)


def test_an_agent_change_takes_reviewed_away_and_an_unchanged_publish_keeps_it(published):
    rt, g, tok = published, published.gate, TOKENS["claude_desktop"]
    c = g.request_access(tok, WF, "To map your work")
    rt.ledger.consent.approve(c["consent_id"], "7d", rt.clock())
    review(rt, "Handle a refund request")
    wid = next(w["id"] for w in rt.catalog.workflows() if w["title"] == "Handle a refund request")
    assert republish(rt, wid)["reviewStatus"] == "reviewed"  # same steps, procedure and prose
    assert [w["workflow"] for w in g.find_workflows(tok, WF)["items"]] == ["Handle a refund request"]

    def reword(p):
        p["stages"][2]["procedure"][0]["text"] = "Refund the full order total to the card, shipping included"

    w = republish(rt, wid, reword)
    assert w["reviewStatus"] == "unreviewed" and w["reviewReset"]["reason"] == "changed"
    assert w["reviewReset"]["note"] == "Changed since your review" and w["reviewReset"]["reviewedRevision"] == w["revision"] - 1
    assert g.find_workflows(tok, WF)["items"] == []  # the changed steps are not shared until the owner looks again
    listed = TestClient(build_app(rt, "mlc_t"), base_url="http://127.0.0.1:7341", headers={"Authorization": "Bearer mlc_t"})
    assert listed.get("/v1/workflows").json()["workflows"][0]["reviewReset"]["reason"] == "changed"
    # the owner's own edit never resets it, and marking it reviewed again clears the note
    rt.catalog.edit(wid, {"review_status": "reviewed", "expected_revision": w["revision"]})
    w = rt.catalog.get(wid)
    w = rt.catalog.edit(wid, {"description": "Refund an order from a ticket.", "expected_revision": w["revision"]})
    assert w["reviewStatus"] == "reviewed" and "reviewReset" not in w


def test_forget_removes_the_range_from_the_catalog(published):
    rt = published
    wid = next(w["id"] for w in rt.catalog.workflows() if w["title"] == "Handle a refund request")
    before = rt.catalog.get(wid)
    rt.catalog.forget(at(-4, "00:00:00"), at(-4, "23:59:59"))
    after = rt.catalog.get(wid)
    day = at(-4, "12:00:00").date().isoformat()
    assert day in json.dumps(before) and not any(e["timestamp"].startswith(day) for s in after["stages"] for e in s["evidence"])
    assert "ORD-20911" not in json.dumps(after["stages"]) and len(after["timing"]["runs"]) == 2
    assert "ORD-20911" not in rt.catalog.backup.read_text()


# ---------------------------------------------------------------------------------------------- record and replay
class ScriptedDriver:
    """Plays the scripted cycle through WorkflowAgents, one role per run, as a routines driver (no process)."""

    name = "scripted"

    def __init__(self, rt):
        self.rt, self.script = rt, None

    def available(self):
        return None

    def run(self, s):
        task = task_of(s.routine)

        def call(tool, args):
            s.on_call(tool, args)
            out = call_tool(self.rt.gate, s.token, tool, args)
            ok = not (isinstance(out, dict) and (out.get("ok") is False or out.get("decision") in ("deny", "error")))
            s.on_result(tool, ok, out.get("error") if isinstance(out, dict) else None, returned_ids(out) if ok else {})
            return out

        a = Agent(self.rt, task, lambda t, x: call(t, x), tok=s.token)
        ROLES[task](a)
        return Outcome("finished", f"{task} done")


def _discover(a):
    a.ws("start")
    c = a.ctx()
    a.call("activity_summary", {"purpose": WF})
    out = a.ws("propose", expected_revision=c["revision"], assignee="deepen", payload={"title": "refund"}, note="Four refund tickets.")
    a.ws("finish", expected_revision=out["revision"], note="One candidate.")


def _maintain(a):
    c = a.ctx()
    a.ws("finish", expected_revision=c["revision"], note="Nothing saved yet.")


def _deepen(a):
    c = a.ctx()
    draft = next(d for d in c["drafts"] if d["assignee"] == "deepen")["id"]
    c = a.ctx(draft_id=draft)
    a.ws("handoff", expected_revision=c["revision"], draft_id=draft, assignee="review", payload=refund_payload(a), note="Procedure recovered.")


def _review(a):
    c = a.ctx()
    open_ = [d for d in c["drafts"] if d["assignee"] == "review" and d["status"] == "open"]
    for d in open_:
        c = a.ctx(draft_id=d["id"])
        bad = copy.deepcopy(c["draft"]["payload"])
        bad["stages"][2]["procedure"][0]["quote"] = "Refund issued twice"
        a.ws("publish", expected_revision=c["revision"], catalog_revision=c["catalogRevision"], draft_id=d["id"], payload=bad, note="Checked.")
        c = a.ctx(draft_id=d["id"])
        a.ws("publish", expected_revision=c["revision"], catalog_revision=c["catalogRevision"], draft_id=d["id"], note="Checked.")
    if not open_:
        c = a.ctx()
        a.ws("finish", expected_revision=c["revision"], catalog_revision=c["catalogRevision"], note="All drafts reviewed.")


ROLES = {"discover": _discover, "maintain": _maintain, "deepen": _deepen, "review": _review}


def test_a_recorded_run_replays_on_another_day(tmp_path, monkeypatch):
    monkeypatch.delenv("MEMORYLAYER_POLICY", raising=False)
    rt = make_rt(tmp_path / "a")
    path = tmp_path / "run.json"
    rt.agents.run_now("record", driver=ScriptedDriver(rt), record=path)
    st = rt.agents.wait(30)
    assert st["state"] == "complete", st
    assert [r["task"] for r in st["runs"]] == ["discover", "maintain", "deepen", "review", "review"]
    rec = load_recording(path)
    assert any(c.get("returned", {}).get("draft_id") for r in rec["runs"] for c in r["calls"])
    assert [c["ok"] for c in rec["runs"][3]["calls"] if c["args"].get("action") == "publish"] == [False, True]
    original = rt.catalog.workflows()[0]

    # the demo replays it days later, on the sample week as it is then: same refs, new times, new ids
    later = NOW + timedelta(days=3)
    rt2 = make_rt(tmp_path / "b", now=later)
    rt2.agents.run_now("demo", driver=ReplayDriver(rec, rt2.gate, rt2.index))
    st2 = rt2.agents.wait(30)
    assert st2["state"] == "complete", st2
    [w] = rt2.catalog.workflows()
    assert w["title"] == original["title"] and w["quality"] == original["quality"] and w["id"] != original["id"]
    assert {e["ref"] for e in w["evidence"]} == {e["ref"] for e in original["evidence"]}
    assert w["evidence"][0]["timestamp"] != original["evidence"][0]["timestamp"]
    draft = next(iter(rt2.catalog.workspace()["drafts"].values()))
    assert draft["rejections"]  # the refused publication happened again, live


def test_recordings_keep_only_content_free_activity_labels(rt):
    rt.agents.run_now("manual", driver=ScriptedDriver(rt))
    st = rt.agents.wait(30)
    labels = " ".join(e["label"] for e in st["activity"])
    assert "Proposing “refund” → deepen" in labels and "Reading the activity overview" in labels
    assert "ORD-" not in labels and "Dana" not in labels
    saved = json.loads(rt.routines.log.path.read_text())
    assert "ORD-" not in json.dumps(saved)



def test_forget_also_clears_what_the_agents_kept(rt):
    rt.agents.run_now("manual", driver=ScriptedDriver(rt))
    assert rt.agents.wait(30)["state"] == "complete"
    rt.agents._event("review", "Searching memory for “ORD-20911 refund”")  # a query an agent might run
    [w] = rt.catalog.workflows()
    rt.drafts.recorded = {w["title"]: {"skill": {"name": "refund", "description": "Refunds.", "instructions": "Refund ORD-20911 first."}}}
    rt.drafts.generate("skill", w, "sonnet")
    assert rt.drafts.skill(w["id"]) and rt.catalog.workspace()["cycle"]["notes"]

    out = rt.forget(at(-4, "00:00:00"), at(-4, "23:59:59"))
    assert out["index"]["workflow_citations"]["skill_drafts"] == 1
    assert rt.drafts.skill(w["id"]) is None and not rt.catalog.workspace()["cycle"]["notes"]
    saved = rt.routines.log.path.read_text()
    assert "ORD-20911" not in saved and "review done" not in saved and "\"detail\"" not in saved and "“" not in saved
    labels = [e["label"] for e in rt.agents.state.activity]
    assert "Searching memory" in labels and "Proposing a draft → deepen" in labels


# ---------------------------------------------------------------------------------------------- activity and the console
def test_activity_summary_and_sessions_cover_the_week(rt):
    ms = rt.index.moments_in(None, NOW - timedelta(days=7), NOW)
    ss = sessions(ms)
    assert len(ss) >= 8 and all(s["start"] <= s["end"] for s in ss)
    tok = rt.clients.mint(client_id("discover"), NAMES["discover"])
    out = rt.gate.activity_summary(tok, WF, iso(at(-4, "00:00:00")), iso(at(-4, "23:59:59")), "Google Chrome", None, None, None)
    s = out["summary"]
    assert [a["name"] for a in s["apps"]] == ["Google Chrome"] and s["total_moments"] >= 10
    assert all("@" not in x["text"] for x in s["snippets"])
    assert rt.gate.receipts.read()[-1]["tool"] == "activity_summary"


def test_workflows_over_the_control_api(published, tmp_path):
    rt = published
    c = TestClient(build_app(rt, "mlc_t"), base_url="http://127.0.0.1:7341")
    c.headers["Authorization"] = "Bearer mlc_t"
    out = c.get("/v1/workflows").json()
    assert [w["title"] for w in out["workflows"]] == ["Handle a refund request", "Ship a hotfix release"]
    wid = out["workflows"][0]["id"]
    one = c.get(f"/v1/workflows/{wid}").json()
    assert one["workflow"]["stages"][0]["evidence"][0]["detail"] and one["skill"] is None and isinstance(one["versions"], list)
    assert c.post(f"/v1/workflows/{wid}/edit", json={"review_status": "reviewed", "expected_revision": one["workflow"]["revision"]}).json()["workflow"]["reviewStatus"] == "reviewed"
    assert c.post(f"/v1/workflows/{wid}/correct", json={"correction": "Also check the refund policy."}).status_code == 200
    md = c.get(f"/v1/workflows/{wid}/markdown").json()["markdown"]
    assert md.startswith("# Handle a refund request") and "Refund issued for ORD-20911" in md
    agents = c.get("/v1/workflows/agents").json()
    assert agents["cycle"]["status"] == "complete" and agents["run"] is None and agents["settings"]["model"] == "sonnet"
    assert c.post("/v1/workflows/agents/settings", json={"model": "gpt"}).status_code == 400
    day = at(-1, "12:00:00").date().isoformat()
    sessions_ = c.get(f"/v1/workflows/day?day={day}").json()["sessions"]
    assert [s["workflow"] for s in sessions_ if s.get("workflow")] == ["Handle a refund request", "Ship a hotfix release"]
    star = c.post("/v1/workflows/stars", json={"start": iso(at(-1, "11:45:00")), "end": iso(at(-1, "11:50:00")), "note": "good example"}).json()
    assert c.get("/v1/workflows/stars").json()["stars"][0]["id"] == star["id"]
    assert c.get("/v1/workflows/day?day=not-a-date").status_code == 400
    assert c.get("/v1/workflows/nope").status_code == 404


# ---------------------------------------------------------------------------------------------- when evidence leaves memory
def local_policy_rt(home):
    """A runtime reading its own copy of the policy, so a test can change exclusions or retention while it runs."""
    home.mkdir(parents=True, exist_ok=True)
    (home / "policy.yaml").write_text((REPO_ROOT / "policy" / "policy.yaml").read_text(encoding="utf-8"), encoding="utf-8")
    return make_rt(home)


def edit_policy(rt, old: str, new: str) -> None:
    path = rt.settings.policy_path
    text = path.read_text(encoding="utf-8")
    assert old in text
    path.write_text(text.replace(old, new), encoding="utf-8")
    st = path.stat()
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 2_000_000_000))  # the policy hot-reloads on a new mtime


def copied_everywhere(rt, search: str) -> str:
    """Let every workflow file take something from the refund runs: the catalog and its backup, a saved version, the
    published draft, the agents' notes and last-run log (with a search for `search`), and a skill draft and a guide
    that repeat a quote word for word. Returns the refund workflow's id; the owner has reviewed it."""
    rt.agents.run_now("manual", driver=ScriptedDriver(rt))
    assert rt.agents.wait(30)["state"] == "complete"
    rt.agents._event("review", f"Searching memory for “{search}”")
    [w] = rt.catalog.workflows()
    review(rt)  # keeps the version before the review, quotes and all
    quote = "Charge for ORD-20911 · $64.00 · succeeded"
    rt.drafts.recorded = {w["title"]: {"skill": {"name": "refund", "description": "Refunds.", "instructions": f"Check: {quote}"},
                                       "sop": {"title": "Refunds", "summary": f"Like {quote}", "steps": []}}}
    for kind in ("skill", "sop"):
        rt.drafts.generate(kind, rt.catalog.owner_record(w), "sonnet")
    rt.catalog.set_profile("I run support at Orbit.")
    return w["id"]


# Random ids memoryd generates itself. A short digit marker such as "4806" turns up inside one of them in a few runs
# out of a hundred, which is a coincidence and not content, so the scan reads the files with those ids blanked.
MACHINE_IDS = re.compile(rb"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}|(?<![0-9a-f])[0-9a-f]{32}(?![0-9a-f])|(?<![0-9a-f])[0-9a-f]{64}(?![0-9a-f])")


def leaks(rt, *markers: str) -> dict:
    """Every file under the workflows and routines folders, byte for byte: which markers it still holds (raw or
    JSON-escaped)."""
    found = {}
    for path in sorted([*(rt.settings.home / "workflows").rglob("*"), *(rt.settings.home / "routines").rglob("*")]):
        if path.is_file():
            raw = MACHINE_IDS.sub(b"<id>", path.read_bytes())
            hit = [m for m in markers if m.encode() in raw or json.dumps(m)[1:-1].encode() in raw]
            if hit:
                found[path.name] = hit
    return found


def outside_agent(rt) -> str:
    tok = rt.clients.mint("claude_desktop")
    c = rt.gate.request_access(tok, WF, "To map your work")
    rt.ledger.consent.approve(c["consent_id"], "7d", rt.clock())
    return tok


def test_a_new_exclusion_purges_what_the_workflows_took_from_it(tmp_path, monkeypatch):
    monkeypatch.delenv("MEMORYLAYER_POLICY", raising=False)
    rt = local_policy_rt(tmp_path)
    wid = copied_everywhere(rt, "stripe charge succeeded")
    tok = outside_agent(rt)
    assert rt.gate.find_workflows(tok, WF)["items"]
    markers = ("succeeded", "pending to card", "Payments — Stripe", "dashboard.stripe.com")  # text, text, window title, URL
    assert {"catalog.json", "catalog.backup.json", "skill-drafts.json", "guides.json", "runs.json"} <= leaks(rt, *markers).keys()

    edit_policy(rt, "      - venmo.com\n", "      - venmo.com\n      - stripe.com\n")
    rep = rt.ingest_now()
    assert rep["purged"] > 0 and not rep["errors"]
    assert leaks(rt, *markers) == {}
    w = rt.catalog.get(wid)
    # "this should not exist": not reviewed any more, flagged for Maintain, noted, and not shared
    assert w["reviewStatus"] == "unreviewed" and w["reviewReset"]["reason"] == "evidence_deleted" and w["needsWorkflowReview"]
    assert w["evidenceDeleted"]["count"] > 0 and any("deleted" in x for x in w["limitations"])
    issue = next(s for s in w["stages"] if s["name"] == "Issue the refund")  # every source was the payments dashboard
    assert issue["evidenceDeleted"] and issue["procedure"] == [] and issue["evidence"] == [] and issue["description"]
    assert w["bottlenecks"] == [] and w["captureSequence"] == []
    assert all(v["workflow"]["reviewStatus"] != "reviewed" for v in rt.catalog.versions(wid))
    assert rt.gate.find_workflows(tok, WF)["items"] == [] and rt.gate.receipts.read()[-1]["withheld"]["by_reason"] == {"not_reviewed": 1}
    draft = next(iter(rt.catalog.workspace()["drafts"].values()))
    assert draft["payload"] == {} and all(h["note"] == "(removed with deleted evidence)" for h in draft["history"])
    assert rt.drafts.skill(wid) is None and rt.drafts.guide(wid) is None
    assert {e["label"] for e in rt.agents.state.activity} >= {"Searching memory"}
    # Maintain sees why, through the same workspace
    [idx] = Agent(rt, "maintain").ctx()["workflows"]
    assert idx["needsWorkflowReview"] and idx["evidenceDeleted"]["count"] > 0


def test_retention_ends_the_quotes_but_keeps_the_reviewed_workflow(tmp_path, monkeypatch):
    monkeypatch.delenv("MEMORYLAYER_POLICY", raising=False)
    rt = local_policy_rt(tmp_path)
    wid = copied_everywhere(rt, "ORD-20911 refund")
    tok = outside_agent(rt)
    before = rt.catalog.get(wid)
    markers = ("ORD-20911", "Order ORD-20911 — Orbit Admin", "Dana Kim")  # the oldest run's text and window title
    assert "catalog.json" in leaks(rt, *markers)

    edit_policy(rt, "retention_days: 30", "retention_days: 3")
    rep = rt.ingest_now()
    assert rep["expired"] > 0 and not rep["errors"]
    assert leaks(rt, *markers) == {}
    w = rt.catalog.get(wid)
    # only verbatim memory ends: the prose, the steps and the timing numbers stay, and so does the owner's review
    assert w["reviewStatus"] == "reviewed" and "reviewReset" not in w and not w.get("evidenceDeleted")
    assert [(s["name"], s["description"]) for s in w["stages"]] == [(s["name"], s["description"]) for s in before["stages"]]
    assert "textRemoved" not in w and all(w[k] == before[k] for k in ("title", "description", "variations", "handoffs", "people"))
    assert w["timing"]["sampleCount"] == 3 and w["timing"]["averageMinutes"] == 5.0
    assert w["timing"]["runs"][0]["summary"] == before["timing"]["runs"][0]["summary"] and w["timing"]["runs"][0]["start"]["expired"]
    procedure = [p for s in w["stages"] for p in s["procedure"]]  # every quote came from the oldest run
    assert len(procedure) == 6 and all(p["expired"] and "quote" not in p and p["text"] for p in procedure)
    assert w["evidenceExpired"]["count"] > 0 and any("expired" in x for x in w["limitations"])
    assert w["quality"]["grade"] == "limited" and w["evidenceStatus"] == "candidate"  # graded on what can still be shown
    assert any("expired under the retention setting" in r for r in w["quality"]["reasons"])
    # still shared with the agent it was shared with, marked, and without the expired quotes
    out = rt.gate.get_workflow(tok, WF, wid)
    [item] = out["items"]
    assert item["workflow"] == "Handle a refund request" and item["evidence_expired"] is True
    assert all("quote" not in p and p["quote_expired"] for st in item["steps"] for p in st["procedure"])
    assert rt.drafts.skill(wid) is None and next(iter(rt.catalog.workspace()["drafts"].values()))["payload"] == {}


def test_forget_removes_the_range_from_every_workflow_file(tmp_path, monkeypatch):
    monkeypatch.delenv("MEMORYLAYER_POLICY", raising=False)
    rt = make_rt(tmp_path)
    wid = copied_everywhere(rt, "ORD-20911 refund")
    markers = ("ORD-20911", "#4801", "Order ORD-20911 — Orbit Admin", "Dana Kim")
    assert {"catalog.json", "catalog.backup.json", "skill-drafts.json", "runs.json"} <= leaks(rt, *markers).keys()

    out = rt.forget(at(-4, "00:00:00"), at(-4, "23:59:59"))
    assert leaks(rt, *markers) == {}
    assert out["index"]["workflow_citations"]["skill_drafts"] == 2 and out["index"]["workflow_citations"]["workflows"] == 1
    w = rt.catalog.get(wid)
    assert w["reviewStatus"] == "unreviewed" and w["reviewReset"]["reason"] == "evidence_deleted" and w["needsWorkflowReview"]
    assert all(s["procedure"] == [] for s in w["stages"]) and w["evidenceStatus"] == "candidate"
    assert w["timing"]["sampleCount"] == 2 and w["frequency"] == "Observed on 2 captured days"  # the forgotten day is not counted


SPECIFIC = re.compile(r"[A-Za-z0-9#$][A-Za-z0-9#$.\-]{3,}")


def specifics(*texts) -> set[str]:
    """Identifier-like tokens: they contain a digit or start with an upper-case letter (order numbers, amounts, names)."""
    return {t for x in texts for t in SPECIFIC.findall(x or "") if any(c.isdigit() for c in t) or t[0].isupper()}


def replayed_and_reviewed(rt) -> None:
    """The recorded agent run (what the guided demo replays), every workflow reviewed by the owner."""
    rt.demo_replay_workflows(0.0)
    assert rt.agents.wait(60)["state"] == "complete"
    assert len(rt.catalog.workflows()) == 3
    review(rt)


def test_forgetting_a_day_leaves_none_of_its_specifics_in_the_agents_prose(tmp_path, monkeypatch):
    """The agents wrote what they read into prose (variations, descriptions) without citing it. Forget must take that too."""
    monkeypatch.delenv("MEMORYLAYER_POLICY", raising=False)
    rt = make_rt(tmp_path)
    replayed_and_reviewed(rt)
    start, end = at(-4, "00:00:00"), at(-4, "23:59:59")
    inside, outside = set(), set()
    for m in rt.index.read_window(None, NOW - timedelta(days=60), NOW + timedelta(days=1)).moments:
        (inside if start <= m.ts <= end else outside).update(specifics(m.text, m.window, m.url))
    day_only = inside - outside
    assert {"#4801", "$129.00", "v1.4.7"} <= day_only
    assert {"catalog.json", "catalog.backup.json"} <= leaks(rt, *day_only).keys()  # in variations and descriptions
    refund = next(w for w in rt.catalog.workflows() if w["title"] == "Handle a customer refund request")
    prose = (refund["description"], [(s["name"], s["description"]) for s in refund["stages"]])

    rt.forget(start, end)
    assert leaks(rt, *day_only) == {}
    # words memory still holds on other days ("Orbit Admin", "Reply") are not forgotten content: that prose stays
    after = rt.catalog.get(refund["id"])
    assert (after["description"], [(s["name"], s["description"]) for s in after["stages"]]) == prose
    assert after["textRemoved"]["renamed"] == [] and not any("description" in f for f in after["textRemoved"]["fields"])
    assert after["variations"] == [] and after["reviewStatus"] == "unreviewed"  # it lost cited moments: R1 still applies
    ship = next(w for w in rt.catalog.workflows() if w["title"] == "Ship an orbit-api release to production")
    removed = ship["textRemoved"]
    assert removed["reason"] == "forget" and {"description", "variations", "handoffs"} <= set(removed["fields"])
    assert ship["description"] == "" and ship["variations"] == [] and ship["needsWorkflowReview"]
    assert any("removed from this workflow's text" in x for x in ship["limitations"])
    merchant = next(w for w in rt.catalog.workflows() if w["title"] == "Approve a new merchant for payouts")
    assert merchant["reviewStatus"] == "reviewed" and "textRemoved" not in merchant  # nothing of it came from that day
    c = TestClient(build_app(rt, "mlc_t"), base_url="http://127.0.0.1:7341", headers={"Authorization": "Bearer mlc_t"})
    listed = {w["id"]: w for w in c.get("/v1/workflows").json()["workflows"]}
    assert listed[ship["id"]]["textRemoved"] == removed  # the console can say what was removed and why


def test_a_new_exclusion_takes_the_specifics_of_its_quotes_out_of_the_prose(tmp_path, monkeypatch):
    monkeypatch.delenv("MEMORYLAYER_POLICY", raising=False)
    rt = local_policy_rt(tmp_path)
    replayed_and_reviewed(rt)
    window = rt.index.read_window(None, NOW - timedelta(days=60), NOW + timedelta(days=1)).moments
    elsewhere = specifics(*(x for m in window if m.app != "Slack" for x in (m.text, m.window, m.url)))
    quotes = [p["quote"] for w in rt.catalog.workflows() for s in w["stages"] for p in s["procedure"] if p["app"] == "Slack"]
    slack_only = specifics(*quotes) - elsewhere
    assert quotes and slack_only and leaks(rt, *slack_only)

    edit_policy(rt, "apps: [1Password,", "apps: [Slack, 1Password,")
    rep = rt.ingest_now()
    assert rep["purged"] > 0 and not rep["errors"]
    assert leaks(rt, *slack_only) == {}
    assert leaks(rt, *quotes) == {}
    touched = [w for w in rt.catalog.workflows() if w.get("textRemoved")]
    assert touched and all(w["textRemoved"]["reason"] == "excluded" and w["variations"] == [] for w in touched)


def test_a_name_that_held_a_forgotten_detail_is_replaced_and_marked(published):
    rt = published
    wid = next(w["id"] for w in rt.catalog.workflows() if w["title"] == "Handle a refund request")
    w = rt.catalog.get(wid)
    rt.catalog.edit(wid, {"trigger": "Dana Kim (ORD-20911) asked me", "expected_revision": w["revision"]})  # the owner's words
    cat = rt.catalog._mutable()  # an agent named things after the one run it saw
    rec = next(x for x in cat["workflows"] if x["id"] == wid)
    rec["title"] = "Refund ORD-20911 for Dana Kim"
    rec["stages"][1]["name"] = "Check charge ORD-20911"
    rec["people"] = ["Dana Kim", "the support lead"]
    cat["agentWorkspace"]["drafts"]["idea"] = {"id": "idea", "status": "open", "assignee": "deepen", "history": [],
                                               "payload": {"title": "Escalations", "description": "Dana Kim escalates."}}
    rt.catalog._write(cat)

    rt.forget(at(-4, "00:00:00"), at(-4, "23:59:59"))
    w = rt.catalog.get(wid)
    assert w["title"] == "Untitled workflow" and w["stages"][1]["name"] == "Step 2"
    assert w["textRemoved"]["renamed"] == ["stages[1].name", "title"] and "people" in w["textRemoved"]["fields"]
    assert w["people"] == ["the support lead"]
    assert w["trigger"] == "Dana Kim (ORD-20911) asked me"  # never the owner's own words
    assert "ORD-20911" not in json.dumps([w["title"], [s["name"] for s in w["stages"]], w.get("variations")])
    assert rt.catalog.workspace()["drafts"]["idea"]["payload"] == {}  # cited nothing from that day, but repeated it
    hot = next(x for x in rt.catalog.workflows() if x["title"] == "Ship a hotfix release")
    assert "textRemoved" not in hot  # its own text holds nothing from that day


def test_a_workflow_left_with_no_evidence_is_deleted_with_its_versions(published):
    rt = published
    review(rt)
    assert rt.catalog.read()["versions"]
    rt.forget(NOW - timedelta(days=8), NOW)
    assert rt.catalog.workflows() == [] and rt.catalog.read()["versions"] == {}
    assert "Handle a refund request" not in rt.catalog.backup.read_text()


def test_every_read_path_rechecks_a_reference_before_showing_it(published):
    """The index lost a day (the catalog has not caught up yet): no reader is shown a quote or excerpt from it."""
    rt = published
    wid = next(w["id"] for w in rt.catalog.workflows() if w["title"] == "Handle a refund request")
    rt.index.delete_range(at(-4, "00:00:00"), at(-4, "23:59:59"))
    m = Agent(rt, "maintain")
    seen = m.ctx(workflow_id=wid)["workflow"]
    assert "ORD-20911" not in json.dumps(seen)
    assert all("quote" not in p and p["quoteWithheld"] for s in seen["stages"] for p in s["procedure"])
    draft = next(d for d in rt.catalog.workspace()["drafts"].values() if (d.get("payload") or {}).get("title") == "Handle a refund request")
    assert "ORD-20911" in json.dumps(draft["payload"]) and "ORD-20911" not in json.dumps(m.ctx(draft_id=draft["id"])["draft"])
    c = TestClient(build_app(rt, "mlc_t"), base_url="http://127.0.0.1:7341", headers={"Authorization": "Bearer mlc_t"})
    shown = c.get(f"/v1/workflows/{wid}").json()["workflow"]
    assert "ORD-20911" not in json.dumps(shown) and all(p["sourceUnavailable"] for s in shown["stages"] for p in s["procedure"])
    assert "ORD-20911" not in c.get(f"/v1/workflows/{wid}/markdown").json()["markdown"]
    # a quote whose moment exists but is outside the reader's grant is withheld too
    from memoryd.workflows.evidence import Resolver

    cursor = rt.gate.policy().decide("cursor", "coding_help").grant
    lo, hi = rt.gate.window(cursor, None)
    narrow = rt.catalog.context("maintain", workflow_id=wid, resolver=Resolver(rt.index, cursor, lo, hi))["workflow"]
    assert not any(p.get("quote") for s in narrow["stages"] for p in s["procedure"]) and narrow["evidence"] == []


# ---------------------------------------------------------------------------------------------- drafting, files, events
def test_drafting_a_skill_or_guide_leaves_a_receipt(published):
    rt = published
    w = next(w for w in rt.catalog.workflows() if w["title"] == "Handle a refund request")
    sent = []
    rt.drafts.model_call = lambda system, user, schema, model: sent.append((user, model)) or {
        "name": "Refunds", "description": "Refund a damaged order.", "instructions": "1. Check the charge."}
    c = TestClient(build_app(rt, "mlc_t"), base_url="http://127.0.0.1:7341", headers={"Authorization": "Bearer mlc_t"})
    assert c.post(f"/v1/workflows/{w['id']}/draft", json={"kind": "skill"}).status_code == 200
    r = rt.ledger.receipts.read()[-1]
    assert r["tool"] == "draft_workflow" and r["client_id"] == "owner" and r["kind"] == "skill" and r["workflow_id"] == w["id"]
    assert r["sent_to_model"] is True and r["model"] == "sonnet" == sent[0][1]
    from memoryd.workflows.evidence import cited_refs

    assert {x["ref"] for x in r["released"]} == cited_refs(w) and all(set(x) == {"ref", "ts", "chars"} for x in r["released"])
    assert sum(x["chars"] for x in r["released"]) == sum(len(p["quote"]) for s in w["stages"] for p in s["procedure"])
    assert r["derived_from"]["chars"] == len(sent[0][0]) - len("Draft a skill from this workflow map:\n")
    assert "Refund issued for ORD-20911" in sent[0][0] and "ORD-20911" not in json.dumps(r)  # sizes, never the text
    # a recorded draft stands in for the model (the sandbox): nothing is sent, and the receipt says so
    rt.drafts.recorded = {w["title"]: {"sop": {"title": "Refunds", "summary": "s", "steps": []}}}
    assert c.post(f"/v1/workflows/{w['id']}/draft", json={"kind": "sop"}).status_code == 200
    r = rt.ledger.receipts.read()[-1]
    assert r["tool"] == "draft_workflow" and r["sent_to_model"] is False and r["released"] == [] and r["model"] is None
    assert len(sent) == 1 and "nothing was sent" in r["note"]
    # where install-skill would write, shown before the owner confirms; the install writes exactly there
    from pathlib import Path

    from memoryd.workflows.drafting import skill_targets

    assert c.get("/v1/workflows/skill-targets").json() == {"targets": [str(p) for p in skill_targets(Path.home())]}
    home = rt.settings.home / "elsewhere"
    (home / ".codex").mkdir(parents=True)
    installed = rt.drafts.install_skill(w["id"], home)["installed"]["paths"]
    assert [str(Path(p).parent.parent) for p in installed] == [str(home / ".claude/skills"), str(home / ".codex/skills")]
    assert skill_targets(home) == [home / ".claude/skills", home / ".codex/skills"]


def test_catalog_files_are_private_crash_safe_and_cheap_to_poll(published):
    rt = published
    import stat

    folder = rt.settings.home / "workflows"
    files = [p for p in folder.iterdir() if p.is_file()]
    assert files and all(stat.S_IMODE(p.stat().st_mode) == 0o600 for p in files) and not [p for p in files if p.name.endswith(".tmp")]
    c = TestClient(build_app(rt, "mlc_t"), base_url="http://127.0.0.1:7341", headers={"Authorization": "Bearer mlc_t"})
    loads = rt.catalog.loads
    for _ in range(5):  # the console polls while the agents run
        assert c.get("/v1/workflows/agents").status_code == 200 and c.get("/v1/workflows").status_code == 200
    assert rt.catalog.loads == loads
    # every saved change is announced to the console: a signal with the revision, never content
    q = rt.events.subscribe()
    w = rt.catalog.workflows()[0]
    rt.catalog.edit(w["id"], {"review_status": "reviewed", "expected_revision": w["revision"]})
    ev = q.get_nowait()
    assert ev["kind"] == "catalog" and ev["revision"] == rt.catalog.read()["revision"] and set(ev) == {"seq", "kind", "at", "revision"}
    # a damaged main file falls back to the backup (the previous version), and the next save repairs it
    good = rt.catalog.read()["revision"]
    rt.catalog.path.write_text("{torn", encoding="utf-8")
    assert rt.catalog.read()["revision"] == good - 1 and rt.catalog.workflows()
    w = rt.catalog.workflows()[0]
    rt.catalog.edit(w["id"], {"review_note": "Checked.", "expected_revision": w["revision"]})
    assert json.loads(rt.catalog.path.read_text())["revision"] == good and json.loads(rt.catalog.backup.read_text())["revision"] == good - 1


def test_an_older_catalog_is_migrated_on_load_and_no_old_copy_is_left(tmp_path):
    point = {"timestamp": "2026-12-01T10:00:00Z", "app": "Slack", "source": "screen", "ref": "ax:1",
             "detail": "OLD-EXCERPT the whole moment", "window": "OLD-WINDOW #support", "speaker": "OLD-SPEAKER"}
    record = {"id": "wf-1", "title": "Post the refund", "revision": 2, "evidence": [point],
              "stages": [{"name": "Post", "description": "d", "procedure": [], "evidence": [point]}]}
    old = {"schemaVersion": 1, "revision": 3, "workflows": [record], "versions": {"wf-1": [{"revision": 1, "workflow": record}]}}
    folder = tmp_path / "workflows"
    folder.mkdir()
    for name in ("catalog.json", "catalog.backup.json", "catalog.tmp"):
        (folder / name).write_text(json.dumps(old), encoding="utf-8")
    cat = WorkflowCatalog(folder, lambda: NOW)
    assert not [p.name for p in folder.iterdir() if b"OLD-" in p.read_bytes()]
    assert cat.read()["schemaVersion"] == 2 and cat.workflows()[0]["stages"][0]["evidence"] == [
        {"timestamp": "2026-12-01T10:00:00Z", "app": "Slack", "source": "screen", "ref": "ax:1"}]
    assert cat.versions("wf-1")[0]["workflow"]["evidence"][0].keys() == {"timestamp", "app", "source", "ref"}


# ---------------------------------------------------------------------------------------------- variables
from memoryd.workflows import variables as vm  # noqa: E402


def refund_with_values(a: Agent) -> dict:
    """The refund job as an agent might leave it: one run's order id still in two steps' text (next to a URL and code
    holding it too), a second run's request quoted in the first step, and two suggested variables: one every example
    of which is in a verified quote of its stage, and one with an example that is not."""
    p = refund_payload(a)
    second = a.moment(-2, "10:20:00")
    p["stages"][0]["procedure"].append({"kind": "input", "text": "Another ticket names ORD-20958",
                                        **cite(second, "asks for a refund of order ORD-20958")})
    p["stages"][0]["evidence"] += ev(second)
    p["stages"][2]["procedure"][0]["text"] = "Refund ORD-20911 to the card, not https://pay.example.com/r/ORD-20911 or `ORD-20911`"
    p["stages"][3]["procedure"][1]["text"] = "Post the refund of ORD-20911 in #support"
    p["variables"] = [
        {"kind": "output", "name": "Ticket", "description": "The support ticket's number",
         "examples": [{"stage": "Tell the customer and log it", "value": "#4801"}]},
        {"kind": "input", "name": "Order id", "description": "The order to refund",
         "examples": [{"stage": "Read the refund request", "value": "ORD-20911"}, {"stage": "Issue the refund", "value": "ORD-20958"}]},
    ]
    return p


@pytest.fixture
def varied(rt):
    """A published refund workflow whose owner made "Order" from selected text (applied across the workflow), added a
    second run's value to it, and accepted the agents' "Ticket" suggestion."""
    drafts, _ = run_cycle(rt, [refund_with_values], tamper=False)
    [w] = rt.catalog.workflows()
    receipt = rt.catalog.workspace()["drafts"][drafts[0]]["receipt"]
    assert receipt["variableSuggestions"] == {"offered": 2, "kept": 1}  # "Order id" had one unquoted example: dropped whole
    [s] = w["variableSuggestions"]
    assert s["name"] == "Ticket" and s["examples"][0]["value"] == "#4801" and s["examples"][0]["field"] == "stages[3].procedure[1]"
    assert "variables" not in w and "Order id" not in json.dumps(w)

    def op(**body):
        return rt.catalog.variable(w["id"], {"expected_revision": rt.catalog.get(w["id"])["revision"], **body})

    v = op(action="create", kind="input", name="Order", description="The order the ticket names", field="stages[2].procedure[0]",
           value="ORD-20911", everywhere=True)
    order = v["variables"][0]
    op(action="add_example", variable_id=order["id"], field="stages[0].procedure[1]", value="ORD-20958")
    op(action="accept", suggestion_id=s["id"])
    return rt, w["id"]


def test_variable_limits_are_checked(published):
    def bad(variables) -> str:
        with pytest.raises(vm.VariableError) as e:
            vm.validate(variables)
        return str(e.value)

    one = lambda i, **kw: {"id": f"v-{i}", "kind": "input", "name": f"Var {i}", "description": "", "examples": [], **kw}  # noqa: E731
    vm.validate([one(i) for i in range(40)])
    assert "at most 40" in bad([one(i) for i in range(41)])
    assert "own id" in bad([one(1, id="has space")]) and "own id" in bad([one(1), one(1, name="Other")])
    assert "own id" in bad([one(1, id="x" * 81)])
    assert "unique" in bad([one(1), one(2, name="var 1")])
    assert "input or an output" in bad([one(1, kind="both")])
    assert "at most 20" in bad([one(1, examples=[{"value": "x"}] * 21)])
    assert "1 to 1000" in bad([one(1, examples=[{"value": " "}])]) and "1 to 1000" in bad([one(1, examples=[{"value": "x" * 1001}])])
    # the same limits through the catalog, plus what only the catalog can check
    rt = published
    w = next(w for w in rt.catalog.workflows() if w["title"] == "Handle a refund request")

    def refused(**body) -> str:
        from memoryd.workflows.catalog import CatalogError

        with pytest.raises(CatalogError) as e:
            rt.catalog.variable(w["id"], {"expected_revision": rt.catalog.get(w["id"])["revision"], **body})
        return str(e.value)

    base = {"action": "create", "kind": "input", "field": "trigger", "value": "Orbit Support"}
    assert "cannot contain" in refused(**base, name="{desk}")
    assert "not in the plain text" in refused(**{**base, "value": "Orbit Supp"}, name="Desk")  # not a whole value
    assert "no longer in this workflow" in refused(**{**base, "field": "stages[9].description"}, name="Desk")
    rt.catalog.variable(w["id"], {**base, "name": "Desk", "expected_revision": w["revision"]})
    assert "already a variable" in refused(**{**base, "field": "outcome", "value": "#support"}, name="desk")
    with pytest.raises(Exception, match="changed"):
        rt.catalog.variable(w["id"], {**base, "name": "Other", "expected_revision": w["revision"]})


def test_a_value_becomes_a_reference_only_as_a_whole_plain_value():
    p = vm.parameterize
    assert p("Refund ORD-1 and ORD-12, then ORD-1.", "ORD-1", "Order") == ("Refund {Order} and ORD-12, then {Order}.", 2)
    assert p("xORD-1 ORD-1x ORD-1_a", "ORD-1", "Order") == ("xORD-1 ORD-1x ORD-1_a", 0)
    assert p("see https://pay.example.com/r/ORD-1 now", "ORD-1", "Order")[1] == 0
    assert p("see pay.example.com/r/ORD-1 or www.example.com?o=ORD-1", "ORD-1", "Order")[1] == 0
    assert p("run `refund ORD-1` or ```\nrefund ORD-1\n```", "ORD-1", "Order")[1] == 0
    assert p("[ORD-1](https://a.example) and {ORD-1}", "ORD-1", "Order")[1] == 0
    assert p("ticket #4801.", "#4801", "Ticket") == ("ticket {Ticket}.", 1)
    assert p("café Lumen", "Lumen", "Shop") == ("café {Shop}", 1) and p("Lumens", "Lumen", "Shop")[1] == 0


def test_making_and_deleting_a_variable_round_trips_the_text(varied):
    rt, wid = varied
    w = rt.catalog.get(wid)
    order = next(v for v in w["variables"] if v["name"] == "Order")
    # the selected field and every other plain occurrence; never the URL or the code
    assert w["stages"][2]["procedure"][0]["text"] == "Refund {Order} to the card, not https://pay.example.com/r/ORD-20911 or `ORD-20911`"
    assert w["stages"][3]["procedure"][1]["text"] == "Post the refund of {Order} in #support"
    assert w["stages"][0]["procedure"][1]["text"] == "Another ticket names {Order}"
    first, second = order["examples"]
    assert first["appliedIn"] == ["stages[2].procedure[0]", "stages[3].procedure[1]"] and second["appliedIn"] == ["stages[0].procedure[1]"]
    # where each value came from: the step's verified quote that holds it (one run each)
    by_ref = {p["ref"]: p for s in w["stages"] for p in s["procedure"]}
    assert "ORD-20911" in by_ref[first["sources"][0]["ref"]]["quote"] and first["sources"][0]["timestamp"].startswith(iso(at(-4, "09:40:00"))[:10])
    assert "ORD-20958" in by_ref[second["sources"][0]["ref"]]["quote"]
    # an owner edit like any other: versions kept, review untouched, the text kept from the agents but still theirs for Forget
    assert len(rt.catalog.versions(wid)) == 3 and w["reviewStatus"] == "unreviewed" and "reviewReset" not in w
    assert w["userEdits"]["stages"] == "variables" and w["stages"][2]["procedure"][0]["userEdited"] == "variables"
    shown = rt.catalog.owner_record(w)
    assert next(v for v in shown["variables"] if v["name"] == "Order")["uses"] == ["stages[0].procedure[1]", "stages[2].procedure[0]",
                                                                                   "stages[3].procedure[1]"]
    assert shown["variableSuggestions"] == [] and next(v for v in w["variables"] if v["name"] == "Ticket")["suggested"]
    # rename rewrites every reference; delete puts each value back where it was applied, byte for byte
    before = {p: vm.get_text(w, p) for p in vm.paths(w)}
    w = rt.catalog.variable(wid, {"action": "update", "variable_id": order["id"], "name": "Order number", "expected_revision": w["revision"]})
    assert w["stages"][3]["procedure"][1]["text"] == "Post the refund of {Order number} in #support"
    w = rt.catalog.variable(wid, {"action": "delete", "variable_id": order["id"], "expected_revision": w["revision"]})
    restored = {p: vm.get_text(w, p) for p in vm.paths(w)}
    assert restored == {p: t.replace("{Order}", "ORD-20911") for p, t in before.items()} | {
        "stages[0].procedure[1]": "Another ticket names ORD-20958"}
    assert [v["name"] for v in w["variables"]] == ["Ticket"]


def test_agents_suggest_but_never_change_the_owners_variables(varied):
    rt, wid = varied
    mine = copy.deepcopy(rt.catalog.get(wid)["variables"])
    texts = [p["text"] for s in rt.catalog.get(wid)["stages"] for p in s["procedure"]]
    ticket = next(v for v in mine if v["name"] == "Ticket")
    w = rt.catalog.variable(wid, {"action": "update", "variable_id": ticket["id"], "description": "Mine now",
                                  "expected_revision": rt.catalog.get(wid)["revision"]})
    mine = copy.deepcopy(w["variables"])

    def agent_tries(p):  # rewrites the steps, reuses the owner's names, and suggests something new
        p["stages"][2]["procedure"][0]["text"] = "Refund the card"
        p["variables"] = [{"kind": "output", "name": "order", "description": "Agent's", "examples": [{"stage": "Read the refund request", "value": "ORD-20911"}]},
                          {"kind": "input", "name": "ticket", "description": "Agent's", "examples": [{"stage": "Tell the customer and log it", "value": "#4801"}]},
                          {"kind": "input", "name": "Amount", "description": "What is refunded",
                           "examples": [{"stage": "Check the order against the charge", "value": "$64.00"}]}]

    w = republish(rt, wid, agent_tries)
    assert w["variables"] == mine  # untouched: ids, names, kinds, descriptions, examples
    assert [p["text"] for s in w["stages"] for p in s["procedure"]] == texts  # the owner's references kept their steps
    assert [s["name"] for s in w["variableSuggestions"]] == ["Amount"]  # names the owner already has are not offered
    assert next(d for d in rt.catalog.workspace()["drafts"].values() if d["status"] == "published"
                and (d.get("receipt") or {}).get("variableSuggestions"))["receipt"]["variableSuggestions"] == {"offered": 3, "kept": 1}
    # dismissed is not offered again, and Maintain sees only the owner's names, never example values
    amount = w["variableSuggestions"][0]
    w = rt.catalog.variable(wid, {"action": "dismiss", "suggestion_id": amount["id"], "expected_revision": w["revision"]})
    w = republish(rt, wid, lambda p: p.update(variables=[{"kind": "input", "name": "AMOUNT", "description": "again",
                                                          "examples": [{"stage": "Check the order against the charge", "value": "$64.00"}]}]))
    assert "variableSuggestions" not in w and w["dismissedVariables"] == ["amount"]
    seen = Agent(rt, "maintain").ctx(workflow_id=wid)["workflow"]["variables"]
    assert seen == [{k: v[k] for k in ("name", "kind", "description")} for v in mine]
    # an agent without suggestions publishes exactly as before: no receipt field, nothing filed
    before = rt.catalog.get(wid)["variables"]
    w = republish(rt, wid)
    assert w["variables"] == before and "variableSuggestions" not in w
    last = max((d for d in rt.catalog.workspace()["drafts"].values() if d["status"] == "published"), key=lambda d: d["receipt"]["revision"])
    assert "variableSuggestions" not in last["receipt"]


def test_an_agent_may_write_a_reference_but_never_make_rename_or_feed_a_variable(varied):
    rt, wid = varied
    before = copy.deepcopy(rt.catalog.get(wid))
    mine = before["variables"]
    order = next(v for v in mine if v["name"] == "Order")

    def agent_tries(p):
        p["description"] = "Refund {Order} after reading the ticket in {Ghost}"  # a reference, and a name nobody made
        p["variables"] = [  # owner-shaped entries in the suggestion channel: the same id, a new meaning, a rename, an example
            {"id": order["id"], "kind": "output", "name": "order", "description": "The agent's meaning",
             "examples": [{"stage": "Read the refund request", "value": "ORD-20958"}]},
            {"id": order["id"], "kind": "input", "name": "Order number", "description": "A rename", "suggested": True,
             "uses": ["title"], "examples": [{"stage": "Read the refund request", "value": "ORD-20958"}]}]
        p["variableSuggestions"] = [{"id": "s-agent", "kind": "input", "name": "Ghost", "description": "", "examples": []}]
        p["dismissedVariables"] = ["ticket"]
        p["userEdits"] = {}

    w = republish(rt, wid, agent_tries)
    assert w["variables"] == mine  # same ids, names, kinds, descriptions and examples: nothing made, renamed or fed
    assert w["description"] == "Refund {Order} after reading the ticket in {Ghost}"  # writing a reference is allowed
    assert w["userEdits"] == before["userEdits"] and w.get("dismissedVariables") == before.get("dismissedVariables")
    view = rt.catalog.owner_record(w)
    assert "description" in next(v for v in view["variables"] if v["name"] == "Order")["uses"]
    assert [v["name"] for v in view["variables"]] == [v["name"] for v in mine]  # {Ghost} stays plain text
    for s in w.get("variableSuggestions") or []:  # at most a suggestion under memoryd's own id, for the owner to decide
        assert s["id"] not in (order["id"], "s-agent") and s["name"].lower() not in ("order", "ghost")
        assert set(s) == {"id", "kind", "name", "description", "examples"}


def test_an_example_not_in_a_quote_is_tied_to_every_moment_its_text_came_from(varied):
    from memoryd.workflows.evidence import cited_refs

    rt, wid = varied
    w = rt.catalog.get(wid)
    second = next(e for v in w["variables"] for e in v["examples"] if e["value"] == "ORD-20958")
    assert "unquoted" not in second and len(second["sources"]) == 1  # the verified quote it was read from
    w = rt.catalog.edit(wid, {"outcome": "The refund is issued from Desk 7", "expected_revision": w["revision"]})
    w = rt.catalog.variable(wid, {"action": "create", "kind": "input", "name": "Desk", "field": "outcome", "value": "Desk 7",
                                  "expected_revision": w["revision"]})
    desk = next(v for v in w["variables"] if v["name"] == "Desk")["examples"][0]
    assert desk["unquoted"] is True and len(desk["sources"]) > 1 and {s["ref"] for s in desk["sources"]} <= cited_refs(w)
    assert rt.catalog.owner_record(w)["variables"][-1]["examples"][0]["unquoted"] is True  # the console says so


def test_outside_agents_get_variables_only_with_the_whole_workflow(published):
    rt, g, tok = published, published.gate, TOKENS["claude_desktop"]
    refund = next(w for w in rt.catalog.workflows() if w["title"] == "Handle a refund request")
    ship = next(w for w in rt.catalog.workflows() if w["title"] == "Ship a hotfix release")
    w = rt.catalog.edit(refund["id"], {"outcome": "The refund is issued and dana.kim@lumen-coffee.example is told",
                                       "expected_revision": refund["revision"]})
    w = rt.catalog.variable(w["id"], {"action": "create", "kind": "input", "name": "Support desk", "field": "trigger",
                                      "value": "Orbit Support", "expected_revision": w["revision"]})
    rt.catalog.variable(w["id"], {"action": "create", "kind": "output", "name": "Customer", "field": "outcome", "description": "Who is told",
                                  "value": "dana.kim@lumen-coffee.example", "expected_revision": w["revision"]})
    rt.catalog.variable(ship["id"], {"action": "create", "kind": "output", "name": "Build", "field": "description",
                                     "value": "release build", "expected_revision": ship["revision"]})
    c = g.request_access(tok, WF, "To map your work")
    rt.ledger.consent.approve(c["consent_id"], "1h", rt.clock())
    # not reviewed: nothing, as before
    assert g.get_workflow(tok, WF, refund["id"])["items"] == [] and "Orbit Support" not in json.dumps(g.receipts.read()[-1])
    review(rt)
    full = g.get_workflow(tok, WF, refund["id"])
    [item] = full["items"]
    assert item["trigger"] == "A customer opens a refund ticket in {Support desk}"
    assert item["variables"] == [
        {"name": "Support desk", "kind": "input", "used_in": ["Starts when"], "examples": ["Orbit Support"]},
        {"name": "Customer", "kind": "output", "description": "Who is told", "used_in": ["Ends with"], "examples": ["[EMAIL]"]}]
    assert "dana.kim" not in json.dumps(full) and "lumen-coffee" not in json.dumps(full)
    # the example values are charged and listed like quotes: the receipt grows by exactly their masked size
    r = g.receipts.read()[-1]
    quotes = sum(len(p["quote"]) for s in item["steps"] for p in s["procedure"] if p.get("quote"))
    assert sum(x["chars"] for x in r["released"]) == quotes + len("Orbit Support") + len("[EMAIL]")
    assert r["masked"].get("EMAIL", 0) >= 1 and "Orbit Support" not in json.dumps(r)
    # a workflow only partly inside the agent's access: its visible steps, no variables
    partial = g.find_workflows(TOKENS["cursor"], "coding_help")["items"][0]
    assert partial["partial"] and "variables" not in partial and "Build" not in json.dumps(partial)
    shipped = g.get_workflow(tok, WF, ship["id"])["items"][0]
    assert shipped["variables"] == [{"name": "Build", "kind": "output", "used_in": ["Summary"], "examples": ["release build"]}]
    # each variable is one entry through gate.Release: without the text field, names and no example values; with it
    # but the example's moments outside the scope, the whole entry with no examples; never a field set to null
    from dataclasses import replace

    from memoryd.gate import Release
    from memoryd.workflows.release import release_variables

    base, stored = rt.gate.policy().decide("cursor", "coding_help").grant, rt.catalog.get(refund["id"])
    no_text = release_variables(stored, {}, Release(replace(base, fields=("time", "app"))))
    assert [v["name"] for v in no_text] == ["Support desk", "Customer"] and all("examples" not in v for v in no_text)
    unseen = release_variables(stored, {}, Release(replace(base, fields=("time", "app", "text"))))
    assert [v["examples"] for v in unseen] == [[], []] and None not in [x for v in unseen for x in v.values()]
    # a budget with room for one entry: that one whole, the next left out and the answer marked cut short
    tight = Release(replace(base, fields=("time", "app", "text"), max_chars=len("Support desk") + len("Starts when")))
    assert release_variables(stored, {}, tight) == [{"name": "Support desk", "kind": "input", "used_in": ["Starts when"], "examples": []}]
    assert tight.truncated and tight.left == 0


def test_exports_carry_inputs_and_outputs_and_the_names(published):
    rt = published
    w = next(w for w in rt.catalog.workflows() if w["title"] == "Handle a refund request")
    w = rt.catalog.variable(w["id"], {"action": "create", "kind": "input", "name": "Support desk", "field": "trigger", "description": "Where tickets arrive",
                                      "value": "Orbit Support", "expected_revision": w["revision"]})
    c = TestClient(build_app(rt, "mlc_t"), base_url="http://127.0.0.1:7341", headers={"Authorization": "Bearer mlc_t"})
    md = c.get(f"/v1/workflows/{w['id']}/markdown").json()["markdown"]
    assert "**Starts when:** A customer opens a refund ticket in {Support desk}" in md
    assert "## Inputs and outputs\n\n### {Support desk} (input)\n\nWhere tickets arrive\n\n- Used in: Starts when\n- Example: Orbit Support (Starts when)" in md
    sent = []
    rt.drafts.model_call = lambda system, user, schema, model: sent.append((system, user)) or (
        {"name": "Refunds", "description": "Refund an order.", "instructions": "1. Read the ticket in {Support desk}."} if "skill" in user
        else {"title": "Refunds", "summary": "s", "prerequisites": [], "steps": [], "exceptions": [], "completion": [], "questions": []})
    skill = c.post(f"/v1/workflows/{w['id']}/draft", json={"kind": "skill"}).json()
    assert "## Inputs and outputs\n\n### {Support desk} (input)" in skill["instructions"] and "Orbit Support" not in skill["instructions"]
    model_saw = json.loads(sent[0][1].split("\n", 1)[1])["workflow"]
    assert model_saw["trigger"].endswith("{Support desk}") and model_saw["variables"][0]["examples"] == ["Orbit Support"]
    assert "{Order}" in sent[0][0]  # the prompt tells the model to keep references and never copy an example
    r = rt.ledger.receipts.read()[-1]
    quotes = sum(len(p["quote"]) for s in w["stages"] for p in s["procedure"])
    assert sum(x["chars"] for x in r["released"]) == quotes + len("Orbit Support") and r["derived_from"]["examples"] == 1
    assert "Orbit Support" not in json.dumps(r)
    guide = c.post(f"/v1/workflows/{w['id']}/draft", json={"kind": "sop"}).json()
    assert guide["inputsAndOutputs"] == [{"name": "Support desk", "kind": "input", "description": "Where tickets arrive", "usedIn": ["Starts when"]}]


def test_team_shares_variable_names_and_examples_only_when_asked(published):
    from memoryd.team.projection import project_workflow

    rt = published
    w = next(w for w in rt.catalog.workflows() if w["title"] == "Handle a refund request")
    w = rt.catalog.variable(w["id"], {"action": "create", "kind": "input", "name": "Support desk", "field": "trigger",
                                      "value": "Orbit Support", "expected_revision": w["revision"]})
    review(rt)
    shown = rt.catalog.owner_record(rt.catalog.get(w["id"]))
    p = project_workflow(shown)
    assert p.content["workflow"]["variables"] == [{"name": "Support desk"}] and p.quotes == []
    assert p.content["workflow"]["trigger"] == "A customer opens a refund ticket in {Support desk}"
    p = project_workflow(shown, {"blocks": {"variable_examples": True}})
    assert p.content["workflow"]["variables"] == [{"name": "Support desk", "example": "Orbit Support"}]
    src = shown["variables"][0]["examples"][0]["sources"][0]
    assert p.quotes == [{"ref": src["ref"], "ts": src["timestamp"], "chars": len("Orbit Support")}]  # on the share's receipt


def test_forgetting_the_day_an_example_came_from_leaves_no_byte_of_it(varied):
    rt, wid = varied
    cat = rt.catalog._mutable()  # an agent wrote that day's order id into the summary
    next(x for x in cat["workflows"] if x["id"] == wid)["description"] = "Refund orders such as ORD-20911 from Orbit Support tickets."
    rt.catalog._write(cat)
    w = rt.catalog.get(wid)
    w = rt.catalog.variable(wid, {"action": "create", "kind": "input", "name": "Desk", "field": "description", "value": "Orbit Support",
                                  "expected_revision": w["revision"]})
    assert w["description"] == "Refund orders such as ORD-20911 from {Desk} tickets." and w["userEdits"]["description"] == "variables"
    cat = rt.catalog._mutable()  # a suggestion still waiting for the owner, from the same day, and a dismissed name
    rec = next(x for x in cat["workflows"] if x["id"] == wid)
    rec["variableSuggestions"] = [{"id": "s-1", "kind": "input", "name": "Total", "description": "d",
                                   "examples": [{"value": "ORD-20911", "field": "stages[0].procedure[0]",
                                                 "sources": [{"ref": rec["stages"][0]["procedure"][0]["ref"], "timestamp": rec["stages"][0]["procedure"][0]["timestamp"]}]}]}]
    rec["dismissedVariables"] = ["order ord-20911"]
    rt.catalog._write(cat)
    assert {"catalog.json", "catalog.backup.json"} <= leaks(rt, "ORD-20911", "#4801").keys()
    assert "ORD-20911" in json.dumps(rt.catalog.read()["versions"][wid])

    rt.forget(at(-4, "00:00:00"), at(-4, "23:59:59"))
    assert leaks(rt, "ORD-20911", "#4801") == {}  # current record, every version, the backup, variables and suggestions
    w = rt.catalog.get(wid)
    order, ticket, desk = (next(v for v in w["variables"] if v["name"] == n) for n in ("Order", "Ticket", "Desk"))
    assert [e["value"] for e in order["examples"]] == ["ORD-20958"]  # the other day's example stays
    assert ticket["examples"] == [] and ticket["description"] == "The support ticket's number"  # name and description stay
    assert desk["examples"] == []  # it came from text the whole workflow was written from, that day included
    # placing a reference did not make the agents' summary the owner's words: it still lost what only that day held
    assert w["description"] == "" and "description" in w["textRemoved"]["fields"]
    assert not w.get("variableSuggestions") and w["dismissedVariables"] == []
    assert all(e.get("value") != "ORD-20911" for v in rt.catalog.versions(wid) for x in v["workflow"].get("variables") or [] for e in x["examples"])


def test_retention_ends_example_values_and_keeps_the_names(tmp_path, monkeypatch):
    monkeypatch.delenv("MEMORYLAYER_POLICY", raising=False)
    rt = local_policy_rt(tmp_path)
    run_cycle(rt, [refund_with_values], tamper=False)
    [w] = rt.catalog.workflows()
    w = rt.catalog.variable(w["id"], {"action": "create", "kind": "input", "name": "Order", "field": "stages[2].procedure[0]",
                                      "value": "ORD-20911", "expected_revision": w["revision"]})
    w = rt.catalog.variable(w["id"], {"action": "add_example", "variable_id": w["variables"][0]["id"], "field": "stages[0].procedure[1]",
                                      "value": "ORD-20958", "expected_revision": w["revision"]})
    review(rt)
    edit_policy(rt, "retention_days: 30", "retention_days: 3")
    rep = rt.ingest_now()
    assert rep["expired"] > 0 and not rep["errors"]
    w = rt.catalog.get(w["id"])
    [order] = w["variables"]
    assert order["name"] == "Order" and [e["value"] for e in order["examples"]] == ["ORD-20958"]
    assert w["reviewStatus"] == "reviewed" and not w.get("variableSuggestions")  # the Ticket suggestion's quote expired: it went whole
    assert all(e["value"] == "ORD-20958" for v in rt.catalog.versions(w["id"]) for x in v["workflow"].get("variables") or [] for e in x["examples"])


def test_variables_over_the_control_api(varied):
    rt, wid = varied
    c = TestClient(build_app(rt, "mlc_t"), base_url="http://127.0.0.1:7341", headers={"Authorization": "Bearer mlc_t"})
    one = c.get(f"/v1/workflows/{wid}").json()["workflow"]
    order = next(v for v in one["variables"] if v["name"] == "Order")
    assert order["uses"] and all(e["value"] and e["sources"] for e in order["examples"])
    listed = c.get("/v1/workflows").json()["workflows"][0]
    assert listed["variables"] == 2 and listed["variableSuggestions"] == 0
    stale = c.post(f"/v1/workflows/{wid}/variables", json={"action": "delete", "variable_id": order["id"], "expected_revision": 1})
    assert stale.status_code == 409
    assert c.post(f"/v1/workflows/{wid}/variables", json={"action": "fly", "expected_revision": one["revision"]}).status_code == 400
    out = c.post(f"/v1/workflows/{wid}/variables", json={"action": "remove_example", "variable_id": order["id"], "example": 1,
                                                          "expected_revision": one["revision"]})
    assert out.status_code == 200 and len(next(v for v in out.json()["workflow"]["variables"] if v["name"] == "Order")["examples"]) == 1
    assert c.post(f"/v1/workflows/{wid}/variables", json={"action": "apply", "variable_id": order["id"],
                                                          "expected_revision": out.json()["workflow"]["revision"]}).status_code == 400
    # an example whose moment the index lost (the catalog has not caught up yet) is not shown to the owner
    rt.index.delete_range(at(-4, "00:00:00"), at(-4, "23:59:59"))
    shown = c.get(f"/v1/workflows/{wid}").json()["workflow"]
    assert "ORD-20911" not in json.dumps(shown["variables"])
    assert next(v for v in shown["variables"] if v["name"] == "Order")["examples"][0]["sourceUnavailable"] is True
