"""Automate my work: the finder proposes, memoryd checks, the owner approves, the automation reads and returns a result.

The finder and the automations are scripted routines drivers (no model, no process): every call goes through the run's
own token, the gate and memoryd's checks, exactly as a model's call over MCP would. The real Claude Code never starts.
"""

import json
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from memoryd.automate.replay import demo_propose, demo_test_run
from memoryd.config import Settings
from memoryd.fixture_capture import WEEK_FIXTURE
from memoryd.routines import Outcome
from memoryd.runtime import build_runtime
from memoryd.server import build_app
from memoryd.tools import dispatch

from . import test_workflows as tw
from .conftest import NOW, fixture_capture
from .test_storage import MARK, marker_forms, residue
from .test_workflows import Agent, cite, ev, refund_payload, review, run_cycle

CONSOLE = "mlc_t"
FIND = "find_automations"


def one_off_payload(a: Agent) -> dict:
    """A workflow seen once: one release, on one day, its moments minutes apart. It does not qualify."""
    d, h, m, v = tw.RELEASE_RUNS[0]
    r = [a.moment(d, f"{h:02d}:{m + i:02d}:00") for i in (0, 2, 4, 6, 7)]
    return {
        "id": None, "title": "Tag a release once", "confidence": 70,
        "description": "Tag main after a merge and watch the release build.", "trigger": "A fix is merged", "outcome": "A tagged build",
        "stages": [
            {"name": "Tag the release", "description": "Tag main and push the tag.", "evidence": ev(r[0], r[1]),
             "procedure": [{"kind": "action", "text": "Push a version tag", **cite(r[1], f"git tag {v} && git push origin {v}")}]},
            {"name": "Wait for the build", "description": "Watch the release run.", "evidence": ev(r[2]),
             "procedure": [{"kind": "check", "text": "Build and tests pass", **cite(r[2], "build ✓ · tests ✓")}]},
        ],
        "captureSequence": ev(r[1], r[2]),
    }


def make(home: Path, week: Path | None = None, demo: bool = False):
    s = Settings(home=home, host="127.0.0.1", port=7341, capture_url="http://capture", capture_key="k", notify=False, demo=demo)
    rt = build_runtime(s, clock=lambda: NOW, capture=fixture_capture(now=NOW, extra=(week or WEEK_FIXTURE,)))
    rt.ingest_now()
    run_cycle(rt, [refund_payload, one_off_payload], tamper=False)
    return rt


@pytest.fixture
def rt(tmp_path, monkeypatch):
    monkeypatch.delenv("MEMORYLAYER_POLICY", raising=False)
    return make(tmp_path / "home")


def wf(rt, word: str) -> dict:
    return next(w for w in rt.catalog.workflows() if word in w["title"].lower())


def api(rt, token=CONSOLE) -> TestClient:
    return TestClient(build_app(rt, CONSOLE), base_url="http://127.0.0.1:7341", headers={"Authorization": f"Bearer {token}"})


class Script:
    """A scripted run: each step is (tool, args) or a function of the run so far returning one. Records every answer."""

    name = "scripted"

    def __init__(self, rt, steps, text="Done."):
        self.rt, self.steps, self.text = rt, steps, text
        self.outs, self.tokens = [], []

    def available(self):
        return None

    def run(self, s):
        self.tokens.append(s.token)
        for step in self.steps:
            tool, args = step(self) if callable(step) else step
            s.on_call(tool, args)
            try:
                out = dispatch(self.rt.gate, s.token, tool, args, listed=True)
            except KeyError:
                out = {"ok": False, "error": f"unknown tool {tool}"}
            ok = not (out.get("ok") is False or out.get("decision") in ("deny", "error"))
            s.on_result(tool, ok, out.get("error"), {})
            self.outs.append(out)
        return Outcome("finished", self.text, cost={"usd": 0.02, "turns": 3})


def proposal(rt, **over) -> dict:
    p = {"action": "create", "workflow_id": wf(rt, "refund")["id"], "steps": [2, 4], "title": "Refund approval cases",
         "does": "Once a week it lists the refunds whose charge differed from the order total and where each one stands.",
         "result": "A Markdown list, one line per case, then a count.", "benefit": "The approval cases in one place.",
         "owner_keeps": ["Issuing any refund", "Replying to customers"], "schedule": "weekly", "schedule_reason": "Refunds come in weekly.",
         "tools": ["search_memory", "recent_activity"], "success_test": "Lists at least one case, or says there were none.",
         "prompt": "Search the last 7 days for refunds whose card charge differs from the order total and list each with "
                   "finance's answer. Use {order_id} for the order. If there are none, say so in one line.",
         "confidence": "medium"}
    return {**p, **over}


def propose(rt, *proposals, text="Proposed one automation."):
    """Run the finder once with a script that reads its context, then submits each proposal in turn."""
    steps = [("automation_workspace", {"action": "context"}),
             *[("automation_workspace", {"action": "propose", "proposal": p}) for p in proposals]]
    finder = Script(rt, steps, text)
    rt.routines.driver_factory = lambda: finder
    rt.automations.find()
    rt.routines.wait("automate", 10)
    return finder


def approved(rt, **edits) -> tuple[str, dict]:
    review(rt)
    propose(rt, proposal(rt))
    [p] = rt.automations.status()["proposals"]
    out = api(rt).post(f"/v1/automations/proposals/{p['id']}/approve", json=edits)
    assert out.status_code == 200, out.text
    return out.json()["id"], p


def test_a_proposal_memoryd_cannot_stand_behind_is_refused_with_its_reason(rt):
    review(rt, "Handle a refund request")  # the one-off workflow stays unreviewed for now
    other = wf(rt, "once")["id"]
    big = "Quillfeather " * 600
    bad = [
        proposal(rt, workflow_id=other),                                   # not reviewed
        proposal(rt, workflow_id="wf_missing"),                            # no such workflow
        proposal(rt, steps=[2, 9]),                                        # a step that does not exist
        proposal(rt, tools=["search_memory", "workflow_workspace"]),       # an internal tool that writes
        proposal(rt, tools=["request_access"]),                            # asks for access: not read-only
        proposal(rt, tools=["automation_workspace"]),                      # the finder's own tool
        proposal(rt, prompt=big),                                          # oversized
        proposal(rt, title="Quillfeather " * 10),                          # oversized field
        proposal(rt, owner_keeps=[]),                                      # nothing stays with the owner
        proposal(rt, schedule="every 5s"),                                 # not a schedule
        proposal(rt, colour="blue"),                                       # an unknown field
    ]
    finder = propose(rt, *bad, proposal(rt), proposal(rt))
    errors = [o.get("error", "") for o in finder.outs[1:]]
    assert "not reviewed by the owner" in errors[0] and "not a workflow in the catalog" in errors[1]
    assert "from 1 to 4" in errors[2]
    assert all("is not a read-only Memory Layer tool" in e for e in errors[3:6])
    assert "at most 6000" in errors[6] and "title is" in errors[7] and "owner_keeps" in errors[8] and "schedule must be" in errors[9]
    assert "unknown field" in errors[10]
    assert finder.outs[-2]["ok"] is True and "Nothing is created" in finder.outs[-2]["message"]
    assert "one per run" in errors[-1]
    # refused calls leave a receipt each (decision error, reason proposal_refused) that never quotes the proposal
    mine = rt.ledger.receipts.read(client_id="ml_automate")
    assert [r["reason"] for r in mine].count("proposal_refused") == len(bad) + 1
    assert "Quillfeather" not in json.dumps(mine) and "blue" not in json.dumps(mine)
    # the non-qualifying workflow, once reviewed, is still refused: memoryd counts its evidence, not the finder
    review(rt)
    finder = propose(rt, proposal(rt, workflow_id=other))
    assert "does not qualify" in finder.outs[1]["error"] and "1 day(s) and 1 separate occasion(s)" in finder.outs[1]["error"]
    check = api(rt).get(f"/v1/automations/workflows/{other}").json()
    assert (check["days"], check["occasions"], check["can_start"]) == (1, 1, False)
    assert api(rt).post("/v1/automations/find", json={"workflow_id": other}).status_code == 400  # "Automate this" says why
    [p] = rt.automations.proposals()
    assert p["status"] == "pending" and p["evidence"]["days"] == 3 and p["evidence"]["occasions"] == 3
    assert not list((rt.settings.home / "routines").glob("auto-*"))  # nothing exists before the owner approves


def test_approval_creates_exactly_the_file_shown_switched_off_with_a_visible_grant(rt):
    review(rt)
    propose(rt, proposal(rt))
    c = api(rt)
    [p] = c.get("/v1/automations").json()["proposals"]
    assert p["prompt"] and p["preview"]["file"].endswith(p["prompt"] + "\n") and "schedule: manual" in p["preview"]["file"]
    edits = {"prompt": p["prompt"] + " Keep it short.", "tools": ["search_memory"], "schedule": "weekly", "model": "haiku"}
    shown = c.post(f"/v1/automations/proposals/{p['id']}/preview", json=edits).json()
    assert not list((rt.settings.home / "routines").glob("auto-*"))  # a preview writes nothing
    assert c.post(f"/v1/automations/proposals/{p['id']}/preview", json={"tools": ["search_memory", "get_workflow"]}).status_code == 400
    a = c.post(f"/v1/automations/proposals/{p['id']}/approve", json=edits).json()
    aid, cid = a["id"], a["client_id"]
    path = rt.settings.home / "routines" / aid / "routine.md"
    assert path.read_text() == shown["file"] == a["file"]
    assert "on_by_default: false" in shown["file"] and "schedule: manual" in shown["file"] and "tools:\n- search_memory\n" in shown["file"]
    assert cid.startswith("ml_auto_") and aid.startswith("auto-") and a["name"] == f"Automation {aid[5:]}"
    r = rt.routines.get(aid)
    assert r.origin == "owner" and r.tools == ("search_memory",) and r.purpose == "automation"
    assert a["on"] is False and rt.routines.tick() is None and a["schedule"] == "weekly" and a["model"] == "haiku"
    assert a["owner_fields"] == ["prompt"] and c.get("/v1/automations").json()["proposals"] == []
    # the grant: an approval in the consent ledger, narrowed to the covered steps' apps and the last 7 days
    assert a["access"]["status"] == "approved" and a["access"]["scope"] == shown["scope"]
    consent = rt.ledger.consent.get(a["access"]["consent_id"])
    assert consent["client_id"] == cid and consent["duration"] == "automation" and consent["expires_at"] is None
    assert consent["grant"]["allow_apps"] == ["Google Chrome", "Slack"] and consent["grant"]["max_lookback_hours"] == 168
    listed = {x["id"]: x for x in c.get("/v1/agents").json()["agents"]}[cid]
    assert listed["kind"] == "memory_layer" and listed["temporary"][0]["purpose"] == "automation"
    assert any(x["id"] == consent["id"] for x in c.get("/v1/consent?status=approved").json()["consent"])
    owner = rt.ledger.receipts.read(1, newest_first=True)[0]
    assert (owner["tool"], owner["client_id"], owner["automation"], owner["tools_granted"]) == ("approve_automation", "owner", aid, ["search_memory"])
    # what the screen lists, and the switch and schedule are the board's
    assert c.post(f"/v1/automations/{aid}/switch", json={"on": True}).json()["on"] is True
    assert c.get(f"/v1/routines/{aid}").json()["on"] is True


def test_the_automations_token_calls_only_its_tools_and_each_result_names_its_receipts(rt):
    aid, _ = approved(rt, tools=["search_memory"])  # recent_activity was narrowed away
    cid = rt.automations.meta(aid)["client_id"]
    run = Script(rt, [("search_memory", {"purpose": "automation", "query": "refund approval charge order total", "time_range": "last_7d"}),
                      ("recent_activity", {"purpose": "automation", "time_range": "last_7d"}),
                      ("get_workflow", {"purpose": "automation", "workflow_id": wf(rt, "refund")["id"]}),
                      ("workflow_workspace", {"action": "context"}),
                      ("automation_workspace", {"action": "context"}),
                      ("search_memory", {"purpose": "writing_help", "query": "refund"})],
                 text="# Refund approval cases\n\n- one case: charge differs from the order total; finance said partial.")
    rt.routines.driver_factory = lambda: run
    c = api(rt)
    c.post(f"/v1/automations/{aid}/run")
    rt.routines.wait(aid, 10)
    first, *refused, other_purpose = run.outs
    assert first["decision"] == "allow" and first["items"]
    assert all(o == {"ok": False, "error": f"unknown tool {t}"} for o, t in
               zip(refused, ("recent_activity", "get_workflow", "workflow_workspace", "automation_workspace")))
    assert other_purpose["decision"] == "deny"  # only its own purpose: it holds no other grant
    receipts = rt.ledger.receipts.read(client_id=cid)
    assert [(r["tool"], r["decision"], r["reason"]) for r in receipts] == [
        ("search_memory", "allow", "consented"), ("recent_activity", "deny", "unknown_tool"), ("get_workflow", "deny", "unknown_tool"),
        ("workflow_workspace", "deny", "unknown_tool"), ("automation_workspace", "deny", "unknown_tool"),
        ("search_memory", "deny", "purpose_not_granted")]
    assert receipts[0]["grant"] == f"consent:{rt.automations.meta(aid)['consent_id']}"
    assert all(i["app"] in ("Google Chrome", "Slack") for i in first["items"])  # inside the approved scope
    assert rt.clients.authenticate(run.tokens[0]) is None  # the run's token died with the run
    view = c.get(f"/v1/automations/{aid}").json()
    [res] = view["results"]
    assert res["text"].startswith("# Refund approval cases") and res["state"] == "finished" and not res["empty"]
    assert res["receipts"] == [r["seq"] for r in receipts] and res["denied"] == 5 and res["cost"]["usd"] == 0.02
    assert res["moments_read"] == len(receipts[0]["released"]) > 0
    assert view["last_result"]["run_id"] == res["run_id"] and view["cost_total"] == {"usd": 0.02, "runs": 1}
    assert view["receipts"] == {"agent": cid}
    # tools can only be narrowed after approval too
    assert c.post(f"/v1/automations/{aid}/edit", json={"tools": ["search_memory", "get_workflow"]}).status_code == 400
    assert c.post(f"/v1/automations/{aid}/edit", json={"schedule": "daily"}).json()["schedule"] == "daily"


def test_forget_removes_results_built_from_the_forgotten_time_down_to_the_bytes(tmp_path, monkeypatch):
    """The finance approval case (day -4) carries a marker. The finder copies it into a proposal (against its
    instructions), the owner approves, a test run quotes it; a second run reads only day -1. Forget day -4, then read
    every file under the home."""
    monkeypatch.delenv("MEMORYLAYER_POLICY", raising=False)
    order = f"ORD-20937-{MARK}"
    week = tmp_path / "week.json"
    week.write_text(WEEK_FIXTURE.read_text(encoding="utf-8").replace("ORD-20937", order), encoding="utf-8")
    home = tmp_path / "home"
    rt = make(home, week)
    review(rt)
    leaky = proposal(rt, does=f"Lists refund approval cases like {order} each week.", title=f"Approvals like {order}")
    propose(rt, leaky)
    propose(rt, proposal(rt, steps=[1], title=f"Tickets like {order}"))  # a second proposal, still waiting
    pending = [p for p in rt.automations.proposals() if p["steps"] == [2, 4]][0]
    aid = api(rt).post(f"/v1/automations/proposals/{pending['id']}/approve", json={}).json()["id"]
    api(rt).post(f"/v1/automations/{aid}/switch", json={"on": True})
    reads = Script(rt, [("search_memory", {"purpose": "automation", "query": f"{order} approval", "time_range": "last_7d"})],
                   text=f"# Refund approval cases\n\n- {order}: charge $139.00 vs order total $129.00; finance said partial.")
    rt.routines.driver_factory = lambda: reads
    rt.automations.test_run(aid)
    rt.routines.wait(aid, 10)
    day = tw.at(-1, "00:00:00")
    later = Script(rt, [("search_memory", {"purpose": "automation", "query": "refund issued", "start": day.isoformat(),
                                           "end": tw.at(-1, "23:59:59").isoformat()})],
                   text="# Refund approval cases\n\nNo refund needed finance's approval yesterday.")
    rt.routines.driver_factory = lambda: later
    rt.automations.test_run(aid)
    rt.routines.wait(aid, 10)
    assert [bool(r["released"]) for r in rt.automations.results(aid)] == [True, True]

    forms = marker_forms()
    routines = home / "routines"
    before = residue(sorted(p for p in routines.rglob("*") if p.is_file()), forms)
    assert {Path(f).name for f in before} >= {"routine.md", "automation.json", "results.json", "automation-proposals.json", "runs.json"}

    out = rt.forget(tw.at(-4, "00:00:00"), tw.at(-4, "23:59:59"))
    assert out["stores"]["automations"]["results"] == 1
    left = residue(sorted(p for p in home.rglob("*") if p.is_file()), forms)
    assert left == {}, f"the marker survived Forget: {left}"
    [kept] = rt.automations.results(aid)  # the run that read only day -1 stays
    assert kept["text"].endswith("yesterday.")
    m = rt.automations.meta(aid)
    assert "[removed]" in m["does"] and m["text_removed"]["reason"] == "forget" and "does" in m["text_removed"]["fields"]
    assert rt.routines.is_on(aid) is False  # its text changed: off until the owner reads it again
    assert "[removed]" in (routines / aid / "routine.md").read_text() and aid in rt.routines.declared


def test_a_new_exclusion_and_retention_drop_the_results_whose_moments_went(rt):
    aid, _ = approved(rt)
    run = Script(rt, [("search_memory", {"purpose": "automation", "query": "refund", "time_range": "last_7d"})], text="# A result\n\nRefunds.")
    rt.routines.driver_factory = lambda: run
    for _ in range(2):
        rt.automations.test_run(aid)
        rt.routines.wait(aid, 10)
    assert len(rt.automations.results(aid)) == 2
    assert rt.automations.reconcile("excluded") is None and rt.automations.reconcile("expired") is None  # nothing it read went
    [first, second] = rt.automations.results(aid)
    gone = first["released"][0]["ref"]
    with rt.index.db.tx() as c:  # an exclusion purges one moment the runs released
        c.execute("DELETE FROM moments WHERE ref = ?", (gone,))
    assert rt.automations.reconcile("excluded") == {"results": 2} and rt.automations.results(aid) == []
    rt.automations.test_run(aid)
    rt.routines.wait(aid, 10)
    with rt.index.db.tx() as c:  # retention takes everything it read
        c.execute("DELETE FROM moments")
    assert rt.automations.reconcile("expired") == {"results": 1} and rt.automations.results(aid) == []


def test_deleting_an_automation_leaves_nothing_and_ends_its_access(rt):
    aid, _ = approved(rt)
    run = Script(rt, [("search_memory", {"purpose": "automation", "query": "refund", "time_range": "last_7d"})], text="# Result\n\nOne case.")
    rt.routines.driver_factory = lambda: run
    rt.automations.test_run(aid)
    rt.routines.wait(aid, 10)
    m = rt.automations.meta(aid)
    c = api(rt)
    c.post(f"/v1/automations/{aid}/edit", json={"schedule": "daily"})
    assert c.delete(f"/v1/automations/{aid}").json() == {"deleted": aid}
    routines = rt.settings.home / "routines"
    assert not (routines / aid).exists()
    # the ledger (receipts, the revoked consent) keeps the audit trail by design; everything else is scanned
    leftover = residue(sorted(p for p in rt.settings.home.rglob("*") if p.is_file() and ".sqlite" not in p.name), [aid, m["client_id"]])
    assert leftover == {}, leftover  # no file, no switch, no run in the log, no client
    assert aid not in rt.routines.declared and c.get(f"/v1/automations/{aid}").status_code == 404
    assert rt.ledger.consent.get(m["consent_id"])["status"] == "revoked"
    res = rt.gate.resolve(m["client_id"], "automation", rt.policy())
    assert res.decision == "deny" and m["client_id"] not in rt.clients.list()
    assert rt.ledger.receipts.read(1, newest_first=True)[0]["tool"] == "delete_automation"
    assert c.get("/v1/automations").json()["automations"] == []


def test_the_finder_cannot_create_an_automation_without_the_owner(rt):
    review(rt)
    tokens = []

    def try_everything(script):
        tok = script.tokens[-1]
        tokens.append(tok)
        out = dispatch(rt.gate, tok, "automation_workspace", {"action": "approve", "proposal": {"id": "x"}}, listed=True)
        return "automation_workspace", {"action": "context"} if out["ok"] is False else {"action": "nope"}

    finder = propose(rt, proposal(rt))
    finder2 = Script(rt, [try_everything], "Tried.")
    rt.routines.driver_factory = lambda: finder2
    rt.automations.find()
    rt.routines.wait("automate", 10)
    assert rt.ledger.receipts.read(client_id="ml_automate", newest_first=True)[1]["reason"] == "action_not_allowed"
    tok = rt.clients.mint("ml_automate", "Automation finder", tools=["automation_workspace"])  # a live finder token
    [p] = rt.automations.proposals()
    for path in ("/v1/automations", f"/v1/automations/proposals/{p['id']}/approve", "/v1/automations/find"):
        r = api(rt, tok).post(path, json={}) if path != "/v1/automations" else api(rt, tok).get(path)
        assert r.status_code == 401
    assert not list((rt.settings.home / "routines").glob("auto-*")) and len(finder.outs) == 2
    assert all("approve" not in t.name for t in __import__("memoryd.tools", fromlist=["REGISTRY"]).REGISTRY)


def test_a_repair_replaces_a_failing_automation_and_a_duplicate_is_refused(rt):
    aid, _ = approved(rt)
    broken = Script(rt, [], text="")
    rt.routines.driver_factory = lambda: broken
    for _ in range(3):
        rt.automations.test_run(aid)
        rt.routines.wait(aid, 10)
    assert rt.automations.health(aid) == "empty"
    finder = propose(rt, proposal(rt), proposal(rt, action="repair", repairs=aid, prompt=proposal(rt)["prompt"] + " Read two searches."))
    assert "propose a repair" in finder.outs[1]["error"] and finder.outs[2]["ok"]
    [p] = rt.automations.status()["proposals"]
    assert p["action"] == "repair" and p["automation_id"] == aid
    before = rt.automations.meta(aid)
    a = api(rt).post(f"/v1/automations/proposals/{p['id']}/approve", json={}).json()
    assert a["id"] == aid and a["repaired_at"] and a["prompt"].endswith("Read two searches.")
    assert rt.ledger.consent.get(before["consent_id"])["status"] == "revoked" and a["access"]["consent_id"] != before["consent_id"]


def test_the_sandbox_replays_propose_approve_and_test_run_without_a_model(tmp_path, monkeypatch):
    monkeypatch.delenv("MEMORYLAYER_POLICY", raising=False)
    rt = make(tmp_path / "home", demo=True)
    c = api(rt)
    assert c.post("/v1/demo/automations/propose", json={"pace": 0}).status_code == 400  # the refund workflow is not reviewed yet
    review(rt)
    assert c.post("/v1/demo/automations/propose", json={"pace": 0}).json()["id"] == "automate"
    rt.routines.wait("automate", 10)
    [p] = c.get("/v1/automations").json()["proposals"]
    assert p["workflow"]["title"] == "Handle a refund request" and p["steps"] == [2, 3] and p["problem"] is None
    assert rt.routines.log.last("automate")["driver"] == "replay" and rt.routines.log.last("automate")["calls"] == 6
    a = c.post(f"/v1/automations/proposals/{p['id']}/approve", json={}).json()
    c.post(f"/v1/demo/automations/{a['id']}/run", json={"pace": 0})
    rt.routines.wait(a["id"], 10)
    view = c.get(f"/v1/automations/{a['id']}").json()
    assert view["last_result"]["text"].startswith("# Refund approval cases") and len(view["last_result"]["receipts"]) == 2
    assert view["last_run"]["driver"] == "replay"


def test_forget_points_out_the_owners_own_words_that_repeat_a_forgotten_detail_and_never_changes_them(rt):
    """Forget never rewrites what the owner typed. When that text repeats a detail only the forgotten day held, Forget's
    answer says where (owner_words), so the owner can remove it by hand; the receipt holds none of it."""
    start, end = tw.at(-4, "00:00:00"), tw.at(-4, "23:59:59")
    inside, outside = set(), set()
    for m in rt.index.read_window(None, NOW - tw.timedelta(days=60), NOW + tw.timedelta(days=1)).moments:
        (inside if start <= m.ts <= end else outside).update(tw.specifics(m.text, m.window, m.url))
    assert "ORD-20911" in inside - outside and "Orbit" in outside  # one detail only that day held, one memory keeps

    aid, _ = approved(rt)
    c = api(rt)
    prompt = "List refunds like ORD-20911 whose card charge differs from the order total, with finance's answer, in Orbit Admin."
    assert c.post(f"/v1/automations/{aid}/edit", json={"prompt": prompt}).status_code == 200
    wid = wf(rt, "refund")["id"]
    w = rt.catalog.get(wid)
    rt.catalog.edit(wid, {"trigger": "A customer asked about ORD-20911 in Orbit Support", "expected_revision": w["revision"]})
    w = rt.catalog.get(wid)
    rt.catalog.edit(wid, {"outcome": "The refund is issued and logged in Orbit Admin", "expected_revision": w["revision"]})
    w = rt.catalog.get(wid)
    with_trigger = next(v["revision"] for v in rt.catalog.read()["versions"][wid] if "ORD-20911" in (v["workflow"].get("trigger") or ""))
    rt.catalog.set_profile("I run refunds at Orbit, ORD-20911 was the odd one.")
    star = rt.catalog.star(tw.at(-1, "09:00:00"), tw.at(-1, "10:00:00"), note="Same as ORD-20911")
    owner_text = (w["trigger"], w["outcome"], rt.catalog.profile()["about"], prompt)
    files = {p: p.read_bytes() for p in (rt.catalog.profile_path, rt.catalog.stars_path)}

    out = c.post("/v1/forget", json={"from": start.isoformat(), "to": end.isoformat()}).json()
    places = {(x["where"], x["id"], x["field"]): x for x in out["owner_words"]}
    trig = places[("workflow", wid, "trigger")]
    assert trig["current"] and trig["versions"] == [with_trigger] and trig["details"] == ["ORD-20911"]
    assert places[("profile", None, "about")]["details"] == ["ORD-20911"]
    assert places[("star", star["id"], "note")]["details"] == ["ORD-20911"]
    assert places[("automation", aid, "prompt")]["details"] == ["ORD-20911"]
    assert ("workflow", wid, "outcome") not in places  # "Orbit Admin" is still in memory: not a forgotten detail
    assert not any("Orbit" in d for x in out["owner_words"] for d in x["details"])

    after = rt.catalog.get(wid)  # detection only: every word the owner typed is still there, byte for byte
    assert (after["trigger"], after["outcome"], rt.catalog.profile()["about"], rt.automations.meta(aid)["prompt"]) == owner_text
    assert all(p.read_bytes() == b for p, b in files.items())
    receipt = rt.ledger.receipts.read(1, newest_first=True)[0]
    assert receipt["tool"] == "forget" and "owner_words" not in json.dumps(receipt) and "ORD-20911" not in json.dumps(receipt)
    again = c.post("/v1/forget", json={"from": start.isoformat(), "to": end.isoformat()}).json()
    assert again["owner_words"] == []  # nothing of that day is left to compare with: the list is about this Forget


def test_ending_an_automations_access_on_agents_switches_it_off_and_says_why(rt):
    """Agents > End access revokes the automation's grant. Left on, it would only run to have every read refused: it is
    switched off, its card says why, and switching it on or test-running it is refused with that reason."""
    aid, _ = approved(rt)
    c = api(rt)
    assert c.post(f"/v1/automations/{aid}/switch", json={"on": True}).json()["on"] is True
    consent = rt.automations.meta(aid)["consent_id"]
    assert c.get(f"/v1/automations/{aid}").json()["access_ended"] is None

    assert c.post(f"/v1/consent/{consent}/revoke").json()["status"] == "revoked"  # what Agents' End access sends
    view = c.get(f"/v1/automations/{aid}").json()
    assert view["on"] is False and rt.routines.is_on(aid) is False
    assert view["access_ended"]["consent_id"] == consent and view["access_ended"]["at"]
    again = c.post(f"/v1/automations/{aid}/switch", json={"on": True})
    assert again.status_code == 409 and "ended this automation's access on Agents" in again.json()["error"]
    assert c.post(f"/v1/automations/{aid}/run").status_code == 409
    assert c.post(f"/v1/automations/{aid}/switch", json={"on": False}).status_code == 200  # off is always allowed
    assert rt.routines.is_on(aid) is False


def test_a_repair_or_a_delete_ending_the_old_grant_is_not_the_owner_ending_access(rt):
    aid, _ = approved(rt)
    c = api(rt)
    broken = Script(rt, [], text="")
    rt.routines.driver_factory = lambda: broken
    for _ in range(3):
        rt.automations.test_run(aid)
        rt.routines.wait(aid, 10)
    c.post(f"/v1/automations/{aid}/switch", json={"on": True})
    propose(rt, proposal(rt, action="repair", repairs=aid, prompt=proposal(rt)["prompt"] + " Read two searches."))
    [p] = rt.automations.status()["proposals"]
    fixed = c.post(f"/v1/automations/proposals/{p['id']}/approve", json={}).json()
    assert fixed["access_ended"] is None and fixed["on"] is True  # its old grant ended, its switch stays as it was
    assert c.delete(f"/v1/automations/{aid}").json() == {"deleted": aid}
