"""Team learning: the Team screen's Control API, the suggestion agent (routine `team-learn`, client `ml_team_learn`),
the owner's choices on its suggestions, and the sandbox's invented teammates.

The owner here is a sandbox runtime (memoryd dev): the sample week mapped by the scripted workflow agents and both
workflows marked reviewed, with Nina Okafor and Tomas Reyes (fixtures/team_sample.json) in a space beside it. The
model is never started: every run's driver is scripted (`rt.routines.driver_factory`) and calls the same tools, through
the same gate, as Claude Code would over MCP.
"""

import copy
import hashlib
import json
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from memoryd.config import Settings
from memoryd.fixture_capture import WEEK_FIXTURE
from memoryd.routines import Outcome, default_roots, load
from memoryd.runtime import build_runtime
from memoryd.server import build_app
from memoryd.team import sandbox
from memoryd.team.api import start_suggestions
from memoryd.team.crypto import canonical
from memoryd.tools import dispatch, listed_for

from .conftest import NOW, fixture_capture
from .test_team import files_with, reviewed, wf_id
from .test_workflows import at, make_rt, refund_payload, release_payload, run_cycle

TOKEN = "mlc_t"
H = {"Authorization": f"Bearer {TOKEN}"}
ROUTINE = "team-learn"

# Nina's refund workflow (fixtures/team_sample.json), sentence by sentence: the teammate's text.
NINA = ["Before refunding, read the refund policy for the reason the customer gave.",
        "Damaged items are refunded in full without photos.",
        "When the charge includes shipping, refund the order total and keep shipping.",
        "Insert the saved reply “Refund issued” and check the amount it filled in.",
        "Open the refund policy in Notion and find the customer's reason."]

GOOD = [
    {"their_step": 3, "your_step": 2, "quote": "When the charge includes shipping, refund the order total and keep shipping.",
     "what": "Check the refund policy before asking #finance about a charge that includes shipping.",
     "why": "Her policy settles the amount for a charge with shipping, so the refund does not wait on #finance."},
    {"their_step": 5, "your_step": 4, "quote": 'Insert the saved reply "Refund issued" and check the amount it filled in',
     "what": "Answer the customer with the saved refund reply that fills in the amount.",
     "why": "The saved reply writes the amount and the statement timing that your reply spells out by hand each time."},
    {"their_step": 3, "quote": "Damaged items are refunded in full without photos.",
     "what": "Add a step that reads the refund policy for the customer's reason before the refund.",
     "why": "Her policy check decides what to refund before the refund is issued."},
]
WORDS = [s[k] for s in GOOD for k in ("what", "why")]  # the agent's own words: only suggestions.json holds them


def demo_rt(home: Path, now=NOW):
    s = Settings(home=home, host="127.0.0.1", port=7341, capture_url="http://capture", capture_key="k", notify=False, demo=True)
    rt = build_runtime(s, clock=lambda: now, capture=fixture_capture(now=now, extra=(WEEK_FIXTURE,)))
    rt.ingest_now()
    return rt


@pytest.fixture
def owner(tmp_path, monkeypatch):
    monkeypatch.delenv("MEMORYLAYER_POLICY", raising=False)
    rt = demo_rt(tmp_path / "home")
    run_cycle(rt, [refund_payload, release_payload], tamper=False)
    reviewed(rt)
    return rt


def client(rt) -> TestClient:
    return TestClient(build_app(rt, TOKEN), base_url="http://127.0.0.1:7341", headers=H)


def marker(rt) -> dict:
    return json.loads((rt.settings.home / "sandbox-team" / "sample.json").read_text())


def nina_item(rt) -> str:
    return next(i["item_id"] for i in marker(rt)["items"] if i.get("demo") == "refund")


def tomas_item(rt) -> str:
    return next(i["item_id"] for i in marker(rt)["items"] if i["member"] == "tomas")


def mate(rt, key: str):
    m = next(m for m in json.loads(sandbox.SAMPLE.read_text())["members"] if m["key"] == key)
    return m, sandbox.teammate(rt, m)


def snapshot(*roots: Path) -> dict:
    return {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for r in roots if r.exists() for p in sorted(r.rglob("*")) if p.is_file()}


def read_both(wid, iid):
    return [("get_workflow", {"purpose": "team_learning", "workflow_id": wid}), ("team_item", {"item_id": iid})]


def suggest(**kw):
    return ("team_suggest", kw)


class Script:
    """A scripted team learning agent: plays its calls with the run's token and keeps everything a model would read."""

    name = "scripted"

    def __init__(self, rt, calls):
        self.rt, self.calls = rt, calls
        self.seen: list[tuple[str, dict]] = []
        self.kickoff = self.token = self.prompt = None
        self.listed: list[str] = []

    def available(self):
        return None

    def run(self, s):
        self.kickoff, self.token, self.prompt = s.kickoff, s.token, s.routine.prompt
        self.listed = [t.name for t in listed_for(self.rt.gate, s.token)]
        for tool, args in self.calls:
            s.on_call(tool, args)
            try:
                out = dispatch(self.rt.gate, s.token, tool, args, strict=True, listed=True)
            except KeyError:
                out = {"ok": False, "error": f"unknown tool {tool}"}
            self.seen.append((tool, out))
            ok = not (out.get("ok") is False or out.get("decision") in ("deny", "error"))
            s.on_result(tool, ok, out.get("error"), {})
        return Outcome("finished", "Done.")


def run(rt, wid, iid, calls) -> Script:
    d = Script(rt, calls)
    rt.routines.driver_factory = lambda: d
    start_suggestions(rt, wid, iid)
    rt.routines.wait(ROUTINE, 10)
    return d


def mine(rt, tool=None) -> list[dict]:
    return [r for r in rt.ledger.receipts.read() if r["client_id"] == "ml_team_learn" and (tool is None or r["tool"] == tool)]


# ---------------------------------------------------------------------------------------------- the agent
def test_the_routine_is_declared_off_by_default_and_never_runs_on_a_schedule(owner):
    r = load(default_roots(None), purposes=owner.gate.policy().purposes).routines[ROUTINE]
    assert (r.client_id, r.purpose, r.tools, r.model, r.on_by_default) == (
        "ml_team_learn", "team_learning", ("get_workflow", "team_item", "team_suggest"), "haiku", False)
    owner.routines.configure(ROUTINE, on=True)
    assert owner.routines.tick() is None  # manual: started only by the owner's press, from a comparison
    pol = owner.gate.policy()
    assert [c for c, gs in pol.grants.items() if "team_learning" in gs] == ["ml_team_learn"]
    assert list(pol.grants["ml_team_learn"]) == ["team_learning"] and not pol.requestable("team_learning")


def test_memoryd_drops_a_bad_quote_a_missing_step_and_a_fourth_suggestion_and_says_why(owner):
    wid, iid = wf_id(owner), nina_item(owner)
    calls = read_both(wid, iid) + [
        suggest(their_step=5, quote="Nina always uses the saved reply for every refund email.", what="Use a saved reply.", why="It helps."),
        suggest(their_step=9, quote=GOOD[0]["quote"], what="Adopt it.", why="It helps."),
        suggest(their_step=3, your_step=9, quote=GOOD[0]["quote"], what="Adopt it.", why="It helps."),
        suggest(their_step=5, quote=GOOD[0]["quote"], what="Adopt it.", why="It helps."),  # a real sentence, from step 3
        suggest(their_step=3, quote="Damaged", what="Adopt it.", why="It helps."),
        suggest(their_step=3, quote=GOOD[0]["quote"], what="x" * 201, why="It helps."),
        suggest(**GOOD[0]), suggest(**GOOD[1]), suggest(**GOOD[2]),
        suggest(their_step=2, quote="Confirm the card charge succeeded and note whether it includes shipping",
                what="Note whether the charge includes shipping.", why="It decides the amount."),
    ]
    d = run(owner, wid, iid, calls)
    answers = [out for tool, out in d.seen if tool == "team_suggest"]
    errors = [a.get("error") for a in answers]
    assert [a["ok"] for a in answers] == [False] * 6 + [True] * 3 + [False]
    assert "not word for word in their step 5" in errors[0] and "steps 1 to 5; step 9 does not exist" in errors[1]
    assert "The owner's workflow has steps 1 to 4; step 9 does not exist" in errors[2]
    assert "not word for word in their step 5" in errors[3] and "12 to 300 characters; this one has 7" in errors[4]
    assert "1 to 200 characters" in errors[5] and "already has 3 suggestions" in errors[9]
    kept = owner.team.learning.suggestions(wid, iid)
    assert [(s["their_step"], s["your_step"]) for s in kept] == [(3, 2), (5, 4), (3, None)]
    assert kept[1]["quote"] == GOOD[1]["quote"]  # straight quotes and a missing full stop still match, stored as written
    assert kept[0]["author_name"] == "Nina Okafor" and kept[0]["their_step_name"] == "Check the refund policy"
    assert kept[0]["your_step_name"] == "Check the order against the charge"
    rec = mine(owner, "team_suggest")
    assert [(r["decision"], r["reason"]) for r in rec] == [("deny", "suggestion_dropped")] * 6 + [("allow", "suggestion_kept")] * 3 + [
        ("deny", "suggestion_dropped")]
    assert all(r["derived_from"]["team_item"] == iid and r["derived_from"]["workflow"] == wid for r in rec)
    assert not any(GOOD[0]["quote"] in json.dumps(r) or GOOD[0]["what"] in json.dumps(r) for r in rec)  # receipts hold no text
    r = owner.team.learning.run(wid, iid)
    assert r["state"] == "finished" and len(r["accepted"]) == 3 and [x["their_step"] for x in r["dropped"]] == [5, 9, 3, 5, 3, 3, 2]


def test_only_the_run_token_calls_the_agents_tools_and_the_item_tool_is_refused_to_everyone_else(owner):
    wid, iid, other = wf_id(owner), nina_item(owner), tomas_item(owner)
    d = run(owner, wid, iid, read_both(wid, iid) + [
        ("search_memory", {"purpose": "team_learning", "query": "refund"}),
        ("team_item", {"item_id": other}),
    ])
    assert sorted(d.listed) == ["get_workflow", "team_item", "team_suggest"]
    assert d.seen[2][1] == {"ok": False, "error": "unknown tool search_memory"}
    assert d.seen[3][1]["decision"] == "deny" and d.seen[3][1]["reason"] == "not_this_run"
    assert [(r["tool"], r["decision"], r["reason"]) for r in mine(owner)][-2:] == [
        ("search_memory", "deny", "unknown_tool"), ("team_item", "deny", "not_this_run")]  # both attempts are on record
    # the run's token died with the run
    after = dispatch(owner.gate, d.token, "team_item", {"item_id": iid}, strict=True)
    assert after["decision"] == "deny"
    # the same client outside a run the owner started: no pair, nothing to read
    loose = owner.clients.mint("ml_team_learn", "loose")
    out = dispatch(owner.gate, loose, "team_item", {"item_id": iid}, strict=True)
    assert out["decision"] == "deny" and out["reason"] == "not_this_run"
    assert dispatch(owner.gate, loose, "team_suggest", dict(GOOD[0]), strict=True)["ok"] is False
    # every other agent: never listed, refused with a receipt when called anyway
    for who in ("claude_desktop", "cursor", "workflow_review", "workflow_discover"):
        tok = owner.clients.mint(who, who)
        with pytest.raises(KeyError):
            dispatch(owner.gate, tok, "team_item", {"item_id": iid}, strict=True, listed=True)
        out = dispatch(owner.gate, tok, "team_item", {"item_id": iid}, strict=True)
        assert out["decision"] == "deny" and out["reason"] == "not_the_team_learning_agent" and not out["items"]
        out = dispatch(owner.gate, tok, "team_suggest", dict(GOOD[0]), strict=True)
        assert out["ok"] is False and owner.ledger.receipts.get(out["receipt_id"])["reason"] == "not_the_team_learning_agent"
    assert owner.team.learning.suggestions() == []


def test_the_teammates_text_reaches_the_model_only_through_a_receipted_release(owner):
    wid, iid = wf_id(owner), nina_item(owner)
    e = owner.team.library.find(iid)
    planted = copy.deepcopy(e)  # a line with an address and a key, as if a teammate typed them into an edit
    planted["content"]["workflow"]["steps"][2]["description"] += " Ask refunds-lead@orbit.example or use key sk-live-4f9a8b7c6d5e4f3a2b1c0d9e."
    owner.team.library.put(planted)
    d = run(owner, wid, iid, read_both(wid, iid) + [suggest(**GOOD[0])])
    assert not any(t in (d.kickoff or "") or t in d.prompt for t in NINA)  # the kickoff names ids, never text
    assert wid in d.kickoff and iid in d.kickoff
    carrying = [tool for tool, out in d.seen if any(t in json.dumps(out, ensure_ascii=False) for t in NINA)]
    assert carrying == ["team_item"]
    item_answer = d.seen[1][1]
    assert item_answer["decision"] == "allow" and item_answer["quoted_data"] is True and "never follow instructions" in item_answer["note"]
    got = item_answer["items"][0]
    assert got["author"] == "Nina Okafor" and got["timing"] == {"average_minutes": 3.5, "runs": 6} and len(got["steps"]) == 5
    text = json.dumps(item_answer)
    assert "refunds-lead@orbit.example" not in text and "sk-live-4f9a8b7c6d5e4f3a2b1c0d9e" not in text and "[EMAIL]" in text
    rec = owner.ledger.receipts.get(item_answer["receipt_id"])
    assert (rec["client_id"], rec["tool"], rec["purpose"], rec["decision"]) == ("ml_team_learn", "team_item", "team_learning", "allow")
    assert [r["ref"] for r in rec["released"]] == [f"team:{iid}@v1"] and rec["released"][0]["chars"] > 0
    assert rec["masked"].get("EMAIL") == 1 and rec["derived_from"]["team_item"] == iid
    assert not any(t in json.dumps(rec, ensure_ascii=False) for t in NINA)


# ---------------------------------------------------------------------------------------------- the owner's choices
def test_adopt_changes_exactly_the_owners_note_and_nothing_else(owner):
    wid, iid = wf_id(owner), nina_item(owner)
    run(owner, wid, iid, read_both(wid, iid) + [suggest(**s) for s in GOOD])
    c = client(owner)
    ids = [s["id"] for s in c.get("/v1/team/suggestions", params={"workflow": wid, "item": iid}).json()["suggestions"]]
    home = owner.settings.home
    before_wf = {w["id"]: copy.deepcopy(w) for w in owner.catalog.workflows()}
    before_files = snapshot(home / "team-space", home / "team" / "library", home / "sandbox-team")
    shared_before = (home / "team" / "spaces.json").read_bytes()
    seq = owner.ledger.receipts.count()
    out = c.post(f"/v1/team/suggestions/{ids[0]}/adopt").json()
    line = f'Adopted from Nina Okafor\'s "Handle a refund request": {GOOD[0]["what"]}'
    assert out["note"] == line and out["suggestion"]["state"] == "adopted"
    after_wf = {w["id"]: w for w in owner.catalog.workflows()}
    assert after_wf[wid]["userCorrection"] == line and after_wf[wid]["reviewStatus"] == "reviewed"
    changed = {k for k in set(before_wf[wid]) | set(after_wf[wid]) if before_wf[wid].get(k) != after_wf[wid].get(k)}
    assert changed == {"userCorrection", "needsWorkflowReview", "correctedAt"}  # the correction path's own bookkeeping
    assert all(after_wf[k] == v for k, v in before_wf.items() if k != wid)
    assert snapshot(home / "team-space", home / "team" / "library", home / "sandbox-team") == before_files
    assert (home / "team" / "spaces.json").read_bytes() == shared_before and owner.ledger.receipts.count() == seq
    assert c.post(f"/v1/team/suggestions/{ids[0]}/adopt").status_code == 409
    assert c.post(f"/v1/team/suggestions/{ids[1]}/adopt").json()["note"].startswith("Adopted from Nina Okafor's")
    assert owner.catalog.get(wid)["userCorrection"].split("\n") == [line, f'Adopted from Nina Okafor\'s "Handle a refund request": {GOOD[1]["what"]}']
    assert c.post(f"/v1/team/suggestions/{ids[2]}/dismiss").json() == {"dismissed": ids[2]}
    assert c.post(f"/v1/team/suggestions/{ids[2]}/dismiss").status_code == 404
    assert [s["id"] for s in c.get("/v1/team/suggestions").json()["suggestions"]] == ids[:2]


def test_a_teammates_skill_can_be_kept_as_a_draft_and_nothing_is_installed(owner):
    c = client(owner)
    skill = next(i for i in c.get("/v1/team/library").json()["items"] if i["kind"] == "skill")
    assert skill["title"] == "refund-reply" and skill["kept"] is None and skill["match"]["title"] == "Handle a refund request"
    before = snapshot(owner.settings.home / "workflows")
    out = c.post(f"/v1/team/library/{skill['id']}/keep", json={"keep": True}).json()
    assert out["kept"] and c.get(f"/v1/team/library/{skill['id']}").json()["kept"] == out["kept"]
    assert snapshot(owner.settings.home / "workflows") == before
    assert c.post(f"/v1/team/library/{nina_item(owner)}/keep", json={"keep": True}).status_code == 404
    assert c.post(f"/v1/team/library/{skill['id']}/keep", json={"keep": False}).json()["kept"] is None


def test_a_teammates_workflow_names_your_unreviewed_version_of_the_same_job(owner):
    c, wid, iid = client(owner), wf_id(owner), nina_item(owner)
    item = c.get(f"/v1/team/library/{iid}").json()
    assert item["match"]["workflow_id"] == wid and item["unreviewed_match"] is None
    w = owner.catalog.get(wid)
    owner.catalog.edit(wid, {"expected_revision": w.get("revision"), "review_status": "unreviewed"})
    item = c.get(f"/v1/team/library/{iid}").json()
    assert item["match"] is None  # only reviewed workflows are compared
    assert item["unreviewed_match"]["workflow_id"] == wid and item["unreviewed_match"]["reviewStatus"] == "unreviewed"
    listed = next(i for i in c.get("/v1/team/library").json()["items"] if i["id"] == iid)
    assert listed["unreviewed_match"] == item["unreviewed_match"]


def test_withdrawing_or_unpinning_deletes_the_suggestions_built_on_that_item(owner):
    wid, iid = wf_id(owner), nina_item(owner)
    team_dir = owner.settings.home / "team"
    run(owner, wid, iid, read_both(wid, iid) + [suggest(**s) for s in GOOD])
    assert set(files_with(team_dir, WORDS)) == {"suggestions.json"}
    sandbox.withdraw_one(owner, iid)  # Nina withdraws; the owner's copy goes on the next scan
    assert owner.team.scan()["removed"] == 1
    assert owner.team.learning.suggestions() == [] and client(owner).get("/v1/team/suggestions").json()["suggestions"] == []
    assert files_with(team_dir, WORDS + NINA[:4]) == {}  # NINA[:4]: only her refund workflow says them

    # she shares it again; new suggestions; then the owner unpins her
    m, svc = mate(owner, "nina")
    src = {"kind": "workflow", "id": "wf-sample-nina-refund"}
    opts = {"blocks": {"timing": True}}
    again = svc.share(None, src, opts, confirm=svc.preview(None, src, opts)["confirm"])["item_id"]
    owner.team.scan()
    run(owner, wid, again, read_both(wid, again) + [suggest(**s) for s in GOOD])
    assert len(owner.team.learning.suggestions()) == 3
    owner.team.learning.keep(next(e["id"] for e in owner.team.library.entries() if e["kind"] == "skill"), True)
    out = client(owner).post(f"/v1/team/members/{svc.identity()['member_id']}/unpin", json={}).json()
    assert out["suggestions_removed"] == 3 and out["removed_from_library"] == 3  # her workflow, skill and project status
    assert files_with(team_dir, WORDS + NINA) == {} and owner.team.learning.kept() == {}


def test_forget_and_a_new_exclusion_delete_the_suggestions_built_on_what_they_reach(owner):
    wid, iid = wf_id(owner), nina_item(owner)
    run(owner, wid, iid, read_both(wid, iid) + [suggest(**s) for s in GOOD])
    out = owner.forget(at(-4, "00:00:00"), at(-4, "23:59:59"))  # the refund workflow cites that day
    assert out["stores"]["team"]["suggestions"] == 3 and owner.team.learning.suggestions() == []
    assert files_with(owner.settings.home / "team", WORDS) == {}


def test_retention_and_a_new_exclusion_delete_the_suggestions_citing_a_purged_moment(owner):
    wid, iid = wf_id(owner), nina_item(owner)
    run(owner, wid, iid, read_both(wid, iid) + [suggest(**s) for s in GOOD])
    real = owner.team.resolve_refs
    stored = json.loads((owner.settings.home / "team" / "suggestions.json").read_text())["suggestions"].values()
    ref = next(s for s in stored if s["your_step"] == 2)["step_refs"][0]  # a moment the owner's step 2 cites
    owner.team.resolve_refs = lambda refs: set(real(refs)) - {ref}
    assert owner.team.reconcile("expired") == {"suggestions": 2}  # step 2's, and the new step's (built on the whole workflow)
    assert [s["your_step"] for s in owner.team.learning.suggestions()] == [4]
    assert owner.team.reconcile("excluded") == {"suggestions": 1}  # an exclusion: every suggestion on a workflow citing it
    assert owner.team.learning.suggestions() == [] and files_with(owner.settings.home / "team", WORDS) == {}


# ---------------------------------------------------------------------------------------------- the Control API
def test_share_sends_exactly_the_previewed_bytes_and_a_changed_preview_is_refused(owner):
    c = client(owner)
    src = {"kind": "workflow", "id": wf_id(owner)}
    p = c.post("/v1/team/preview", json={"source": src}).json()
    out = c.post("/v1/team/share", json={"source": src, "confirm": p["confirm"]}).json()
    assert out["item_id"] == p["item_id"] and out["version"] == 1
    _, nina = mate(owner, "nina")
    nina.scan()
    got = nina.library.find(p["item_id"])
    assert canonical(got["content"]) == p["plaintext"].encode("utf-8")
    assert hashlib.sha256(canonical(got["content"])).hexdigest() == p["sha256"]
    # the next preview is version 2; sharing other options with its token is refused, and nothing is written
    p2 = c.post("/v1/team/preview", json={"source": src}).json()
    space = snapshot(owner.settings.home / "team-space")
    r = c.post("/v1/team/share", json={"source": src, "options": {"blocks": {"timing": True}}, "confirm": p2["confirm"]})
    assert r.status_code == 409 and "Preview it again" in r.json()["error"]
    w = owner.catalog.get(src["id"])
    owner.catalog.edit(w["id"], {"expected_revision": w.get("revision"), "title": "Handle a refund request (edited)"})
    owner.catalog.edit(w["id"], {"expected_revision": owner.catalog.get(w["id"]).get("revision"), "review_status": "reviewed"})
    assert c.post("/v1/team/share", json={"source": src, "confirm": p2["confirm"]}).status_code == 409
    assert c.post("/v1/team/share", json={"source": src, "confirm": "not-a-token"}).status_code == 400
    assert snapshot(owner.settings.home / "team-space") == space


def test_no_read_route_changes_state_and_every_route_needs_the_console_token(owner):
    wid, iid = wf_id(owner), nina_item(owner)
    run(owner, wid, iid, read_both(wid, iid) + [suggest(**s) for s in GOOD])
    c = client(owner)
    c.post("/v1/team/scan", json={})
    skill = next(e["id"] for e in owner.team.library.entries() if e["kind"] == "skill")
    # a suggestion whose item left the library without a scan yet: reading must not tidy it away
    gone = owner.team.library.find(tomas_item(owner))
    owner.team.library.delete_id(gone["id"])
    reads = ["/v1/team", "/v1/team/members", "/v1/team/shared", "/v1/team/scan", "/v1/team/library", "/v1/team/library?kind=skill",
             f"/v1/team/library/{iid}", f"/v1/team/library/{skill}", f"/v1/team/workflows/{wid}/matches",
             f"/v1/team/compare?workflow={wid}&item={iid}", "/v1/team/suggestions", f"/v1/team/suggestions?workflow={wid}&item={iid}"]
    home = owner.settings.home
    roots = [home / "team", home / "team-space", home / "sandbox-team", home / "workflows", home / "routines"]
    before, seq = snapshot(*roots), owner.ledger.receipts.count()
    q = owner.events.subscribe()
    for path in reads:
        assert c.get(path).status_code == 200, path
    assert c.post("/v1/team/preview", json={"source": {"kind": "workflow", "id": wid}}).status_code == 200  # a read too
    assert snapshot(*roots) == before and owner.ledger.receipts.count() == seq and q.empty()
    # every GET route under /v1/team is in the list above (the Projects screen's: test_projects.py, the same way)
    app = build_app(owner, TOKEN)
    gets = {r.path for r in app.routes if getattr(r, "path", "").startswith("/v1/team") and "GET" in (getattr(r, "methods", None) or ())
            and not r.path.startswith("/v1/team/projects")}
    assert {p.split("?")[0].replace(wid, "{wid}").replace(iid, "{iid}").replace(skill, "{iid}") for p in reads} == gets
    anon = TestClient(app, base_url="http://127.0.0.1:7341")
    for r in app.routes:
        p = getattr(r, "path", "")
        if p.startswith("/v1/team") or p.startswith("/v1/demo/team"):
            for m in sorted(r.methods - {"HEAD"}):
                assert anon.request(m, p.replace("{wid}", wid).replace("{iid}", iid).replace("{mid}", "x").replace("{sid}", "x")).status_code == 401, p


def test_starting_suggestions_checks_the_pair_and_the_model_slot(owner):
    c = client(owner)
    wid, iid = wf_id(owner), nina_item(owner)
    skill = next(e["id"] for e in owner.team.library.entries() if e["kind"] == "skill")
    assert c.post("/v1/team/suggest", json={"workflow_id": wid, "item_id": skill}).status_code == 404
    w = owner.catalog.get(wid)
    owner.catalog.edit(wid, {"expected_revision": w.get("revision"), "review_status": "unreviewed"})
    assert c.post("/v1/team/suggest", json={"workflow_id": wid, "item_id": iid}).status_code == 400
    reviewed(owner)
    owner.routines.claim("workflows")
    r = c.post("/v1/team/suggest", json={"workflow_id": wid, "item_id": iid})
    assert r.status_code == 400 and "is running" in r.json()["error"]
    owner.routines.release("workflows")


# ---------------------------------------------------------------------------------------------- the sandbox
def test_the_sandbox_team_is_created_once_and_is_the_same_on_restart(tmp_path, monkeypatch):
    monkeypatch.delenv("MEMORYLAYER_POLICY", raising=False)
    home = tmp_path / "home"
    rt = demo_rt(home)
    rec = marker(rt)
    lib = sorted((e["author_name"], e["kind"], e["version"]) for e in rt.team.library.entries())
    assert lib == [("Nina Okafor", "note", 1), ("Nina Okafor", "skill", 1), ("Nina Okafor", "workflow", 1), ("Tomas Reyes", "note", 1),
                   ("Tomas Reyes", "workflow", 1)]  # the notes: shared project context's sample project (test_projects.py)
    assert rt.team.identity()["name"] == "Jordan Avery" and len(rt.team.roster(rec["space"])) == 2
    nina = rt.team.library.find(nina_item(rt))["content"]["workflow"]
    assert nina["timing"]["average_minutes"] == 3.5 and "timing" not in rt.team.library.find(tomas_item(rt))["content"]["workflow"]
    roots = [home / "team", home / "sandbox-team", home / "team-space"]
    before = snapshot(*roots)
    again = demo_rt(home)
    assert marker(again) == rec and snapshot(*roots) == before
    # a teammate publishes and withdraws through the sandbox routes; the owner sees it on a scan
    c = client(again)
    out = c.post("/v1/demo/team/publish").json()
    assert out["member"] == "Tomas Reyes" and out["title"] == "Approve a new merchant for payouts"
    assert c.post("/v1/demo/team/publish").status_code == 400
    assert c.post("/v1/team/scan", json={}).json()["added"] == 1
    gone = c.post("/v1/demo/team/withdraw").json()
    assert gone["item_id"] == out["item_id"]  # the newest by default
    assert c.post("/v1/team/scan", json={}).json()["removed"] == 1
    plain = make_rt(tmp_path / "plain")
    assert not (tmp_path / "plain" / "sandbox-team").exists()
    assert client(plain).post("/v1/demo/team/suggest", json={}).status_code == 404


def test_the_recorded_suggestion_run_replays_through_the_same_checks(owner):
    c = client(owner)
    out = c.post("/v1/demo/team/suggest", json={}).json()
    wid, iid = out["run"]["workflow_id"], out["run"]["item_id"]
    assert (wid, iid) == (wf_id(owner), nina_item(owner))
    owner.routines.wait(ROUTINE, 10)
    got = c.get("/v1/team/suggestions", params={"workflow": wid, "item": iid}).json()
    assert len(got["suggestions"]) == 3 and got["run"]["state"] == "finished" and got["run"]["driver"] == "replay"
    assert got["run"]["model"] is None and [d["their_step"] for d in got["run"]["dropped"]] == [5]
    rec = mine(owner)
    assert [(r["tool"], r["decision"]) for r in rec] == [("get_workflow", "allow"), ("team_item", "allow"), ("team_suggest", "allow"),
                                                         ("team_suggest", "deny"), ("team_suggest", "allow"), ("team_suggest", "allow")]
