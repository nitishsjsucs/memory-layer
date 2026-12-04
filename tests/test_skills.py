"""Skill learning on the sample week: the learner is a routine (off by default), its two tools are checked by memoryd,
what it saves is a draft in <home>/skills/ until the owner installs it, and Forget, exclusions and retention reach it.

The learner here is scripted (memoryd/skills/replay.py): the same tool calls a model would make, through the run's own
token. The real `claude` is never started.
"""

import copy
import json
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from memoryd.config import Settings
from memoryd.console_views import forget_preview
from memoryd.fixture_capture import WEEK_FIXTURE
from memoryd.routines import Outcome
from memoryd.runtime import build_runtime
from memoryd.server import build_app
from memoryd.skills.replay import Script, call, load_recording, translate
from memoryd.workflows.drafting import skill_targets

from .conftest import NOW, fixture_capture
from .test_registry import rpc
from .test_workflows import at, edit_policy, local_policy_rt, make_rt

LEARNER, CLIENT = "skill-learner", "ml_skill_learner"
RECORDED = load_recording()
SAVE = next(c["args"] for c in RECORDED["calls"] if c["tool"] == "skill_save")
INVENTORY = {"tool": "skill_inventory", "args": {}}
# Words only the saved skill holds (its name, a phrase of its instructions, its scenarios) and its quotes.
NAME = SAVE["name"]
PHRASES = (NAME, "Never issue a refund on your own", "keeps customer names", "keep shipping unless the item arrived damaged",
           "Priya: partial, keep shipping", "amounts differ")


@pytest.fixture
def rt(tmp_path, monkeypatch):
    monkeypatch.delenv("MEMORYLAYER_POLICY", raising=False)
    rt = make_rt(tmp_path / "home")
    rt.skills.install_home = tmp_path / "agents-home"  # never the real home's agent folders
    return rt


def save(**changes) -> dict:
    args = copy.deepcopy(SAVE)
    args.update(changes)
    return {"tool": "skill_save", "args": args}


def learn(rt, *calls, final="done") -> list:
    """One learner run (the routine, its token, its tools) that makes exactly these calls. Returns every answer."""
    drv = Script(rt.gate, list(calls), final)
    rt.routines.start(LEARNER, "manual", driver=drv)
    view = rt.routines.wait(LEARNER, 15)
    assert view["state"] == "idle" and view["last_run"]["state"] == "finished", view["last_run"]
    return drv.results


def receipt(rt, out) -> dict:
    return rt.ledger.receipts.get(out["receipt_id"])


def files(root: Path) -> list[Path]:
    return sorted(p for p in root.rglob("*") if p.is_file())


def holding(root: Path, *needles: str) -> dict:
    """Which needles each file under `root` holds, byte for byte (as written, or JSON-escaped)."""
    out = {}
    for p in files(root):
        raw = p.read_bytes()
        hit = [n for n in needles if n.encode() in raw or json.dumps(n)[1:-1].encode() in raw]
        if hit:
            out[str(p.relative_to(root))] = hit
    return out


# ---------------------------------------------------------------------------------------------- the routine
def test_the_learner_is_a_routine_off_by_default_on_haiku_every_6h_with_180s():
    from .test_routines import BUILTIN

    r = BUILTIN[LEARNER]
    assert (r.client_id, r.purpose, r.model, r.timeout_s, r.schedule, r.on_by_default) == (
        CLIENT, "skill_learning", "haiku", 180, "every 6h", False)
    assert r.tools == ("skill_inventory", "activity_summary", "search_memory", "recent_activity", "skill_save")
    assert "chat" not in " ".join(r.tools) and "skill_save once" in r.prompt


def test_the_learners_grant_leaves_out_ai_chats(rt):
    from datetime import datetime, timezone

    from memoryd.capture import Moment
    from memoryd.scope import in_scope

    g = rt.policy().grants[CLIENT]["skill_learning"]
    assert set(g.sources) == {"screen", "input"}  # never audio
    t = datetime(2026, 12, 1, 12, tzinfo=timezone.utc)
    span = (t.replace(day=1, hour=0), t.replace(day=2))
    for app, window, url in (("Code", "refunds.md — Orbit", None), ("Google Chrome", "Refunds · Stripe", "https://dashboard.stripe.com/x")):
        assert in_scope(Moment("frame:1", t, "screen", "x", app, window, url), g, *span) == (True, "")
    for app, window, url, why in (("Cursor", "Claude Code — refunds", None, "window_denied"),
                                  ("Terminal", "✳ Claude Code", None, "window_denied"),
                                  ("Google Chrome", "ChatGPT", "https://chatgpt.com/c/1", "site_not_allowed"),
                                  ("ChatGPT", "Refunds", None, "app_not_allowed"),
                                  ("Claude", "Refunds", None, "app_not_allowed")):
        assert in_scope(Moment("frame:1", t, "screen", "x", app, window, url), g, *span) == (False, why), (app, window)


def test_it_does_not_run_on_schedule_until_switched_on(rt):
    runs = []

    def factory():
        runs.append(1)
        return Script(rt.gate, [INVENTORY], "nothing")

    rt.routines.driver_factory = factory
    assert rt.routines.is_on(LEARNER) is False and rt.routines.next_due(LEARNER) is None
    assert rt.routines.tick() is None and runs == []  # off by default: never by itself
    rt.routines.configure(LEARNER, on=True)
    assert rt.routines.tick() == LEARNER
    rt.routines.wait(LEARNER, 10)
    assert runs == [1] and rt.routines.tick() is None  # ran; due again in 6 hours
    assert rt.routines.log.last(LEARNER)["state"] == "finished"


# ---------------------------------------------------------------------------------------------- the tools
def test_the_learners_token_lists_and_calls_only_its_tools(rt):
    seen = {}

    class Probe:
        name = "probe"

        def available(self):
            return None

        def run(self, s):
            seen["token"] = s.token
            with TestClient(build_app(rt, "mlc_t"), base_url="http://127.0.0.1:7341") as c:
                seen["listed"] = [t["name"] for t in rpc(c, s.token, "tools/list")["tools"]]
                for tool, args in (("get_context", {"task": "refunds"}), ("workflow_workspace", {"action": "context"}),
                                   ("reconstruct_day", {"purpose": "skill_learning"})):
                    out = rpc(c, s.token, "tools/call", {"name": tool, "arguments": args})
                    seen[tool] = (out["isError"], rt.ledger.receipts.read(1, newest_first=True)[0])
                ok = rpc(c, s.token, "tools/call", {"name": "skill_inventory", "arguments": {}})
                seen["inventory"] = json.loads(ok["content"][0]["text"])
            return Outcome("finished", "probed")

    rt.routines.start(LEARNER, "manual", driver=Probe())
    rt.routines.wait(LEARNER, 10)
    assert seen["listed"] == ["search_memory", "recent_activity", "activity_summary", "skill_inventory", "skill_save"]
    for tool in ("get_context", "workflow_workspace", "reconstruct_day"):
        is_error, rec = seen[tool]
        assert is_error and (rec["tool"], rec["client_id"], rec["decision"], rec["reason"]) == (tool, CLIENT, "deny", "unknown_tool")
    assert seen["inventory"]["ok"] is True
    assert rt.clients.authenticate(seen["token"]) is None  # revoked when the run ended


def test_no_other_agent_can_call_the_learners_tools(rt):
    cursor, discover = rt.clients.mint("cursor"), rt.clients.mint("workflow_discover", "Discover")
    for tok, who in ((cursor, "cursor"), (discover, "workflow_discover")):
        for tool, args in (("skill_inventory", {}), ("skill_save", SAVE)):
            # through MCP the tool is not even listed: "unknown tool", and the attempt is on record
            assert call(rt.gate, tok, tool, args) == {"ok": False, "error": f"unknown tool {tool}"}
            last = rt.ledger.receipts.read(1, newest_first=True)[0]
            assert (last["tool"], last["client_id"], last["decision"], last["reason"]) == (tool, who, "deny", "unknown_tool")
            # called directly (the Python API), the tool itself refuses before reading or saving anything
            out = rt.gate.call_tool(tool, tok, args)
            assert out["ok"] is False and receipt(rt, out)["reason"] == "not_the_skill_learner"
    assert rt.skills.store.drafts() == []


def test_an_accepted_skill_is_a_draft_in_the_skills_folder_and_nowhere_else(rt, tmp_path):
    before = {str(p) for p in files(rt.settings.home)}
    results = learn(rt, *translate(RECORDED["calls"], rt.clock), final=RECORDED["final"])
    out = results[-1]
    assert out["ok"] is True and out["saved"] == NAME and out["status"] == "draft" and out["updated"] is False
    [d] = rt.skills.store.drafts()
    assert d["name"] == NAME and len(d["evidence"]) == 3 and len(d["scenarios"]) == 3
    assert len({e["timestamp"][:10] for e in d["evidence"]}) >= 2 and all(e["ref"] and e["quote"] for e in d["evidence"])
    # the instructions and quotes are under <home>/skills/ and nowhere else; no agent folder was written
    where = holding(rt.settings.home, "Never issue a refund on your own", "keeps customer names")
    assert set(where) == {"skills/learned.json"}, where
    assert not (tmp_path / "agents-home").exists()
    new = {str(p.relative_to(rt.settings.home)) for p in files(rt.settings.home)} - {str(Path(p).relative_to(rt.settings.home)) for p in before}
    assert {"skills/learned.json", "skills/learner-state.json"} <= new
    state = (rt.settings.home / "skills" / "learner-state.json").read_text()
    assert not any(p in state for p in PHRASES)  # the learner's own state holds no content
    # the receipts say what was saved by reference, never the text
    rec = receipt(rt, out)
    assert rec["tool"] == "skill_save" and rec["client_id"] == CLIENT and rec["decision"] == "allow" and rec["released"] == []
    assert [e["ref"] for e in rec["derived_from"]["evidence"]] == [e["ref"] for e in d["evidence"]]
    for r in rt.ledger.receipts.read():
        assert not any(p in json.dumps(r, ensure_ascii=False) for p in PHRASES[1:]), r


def refused(rt, *calls) -> dict:
    out = learn(rt, INVENTORY, *calls)[-1]
    assert out["ok"] is False, out
    rec = receipt(rt, out)
    assert rec["decision"] == "error" and rec["reason"] == out["refused"] and rec["client_id"] == CLIENT
    assert not any(p in json.dumps(rec, ensure_ascii=False) for p in PHRASES)  # a refusal never repeats the proposal
    return out


def evidence(*items) -> list[dict]:
    return translate([{"timestamp": t, "app": a, "quote": q} for t, a, q in items], NOW and (lambda: NOW))


SLACK = ("@-4T15:13:00", "Slack", "Priya: partial, keep shipping")
STRIPE = ("@-4T15:12:00", "Google Chrome", "charge includes $10.00 shipping, order total $129.00: amounts differ")
NOTION = ("@-3T16:45:00", "Notion", "partial refunds keep shipping unless the item arrived damaged")


def test_save_is_refused_when_a_quote_is_not_in_the_cited_moment(rt):
    out = refused(rt, save(evidence=evidence(("@-4T15:13:00", "Slack", "Priya: full refund, keep shipping"), NOTION)))
    assert out["refused"] == "quote_not_found" and "evidence[0]" in out["error"]
    # the right words at another moment (one second off, or another app) are not that moment's words either
    assert refused(rt, save(evidence=evidence(("@-4T15:13:01", "Slack", SLACK[2]), NOTION)))["refused"] == "quote_not_found"
    assert refused(rt, save(evidence=evidence(("@-4T15:13:00", "Notion", SLACK[2]), NOTION)))["refused"] == "quote_not_found"
    assert rt.skills.store.drafts() == []


def test_save_is_refused_when_every_quote_is_from_one_day(rt):
    out = refused(rt, save(evidence=evidence(STRIPE, SLACK)))
    assert out["refused"] == "one_day" and rt.skills.store.drafts() == []


def test_save_is_refused_for_a_second_skill_in_one_run(rt):
    second = save(name="ask-finance-before-a-partial-refund",
                  description="Ask the finance channel which amount to refund when a charge and an order total differ.")
    results = learn(rt, INVENTORY, save(evidence=evidence(STRIPE, SLACK, NOTION)), second, save())
    assert results[1]["ok"] is True
    assert [r["refused"] for r in results[2:]] == ["already_saved", "already_saved"]
    assert [d["name"] for d in rt.skills.store.drafts()] == [NAME]
    # the next run may save again: a run is its own token
    assert learn(rt, INVENTORY, save(**second["args"] | {"evidence": evidence(STRIPE, SLACK, NOTION)}))[-1]["ok"] is True


def test_save_needs_the_inventory_first_and_stops_after_three_refusals(rt):
    out = learn(rt, save(evidence=evidence(SLACK, NOTION)))[-1]
    assert out["refused"] == "inventory_first"
    bad = save(name="Not A Name")
    results = learn(rt, INVENTORY, bad, bad, bad, save(evidence=evidence(SLACK, NOTION)))
    assert [r.get("refused") for r in results[1:]] == ["form", "form", "form", "too_many_attempts"]


def test_save_is_refused_for_a_name_the_owner_dismissed(rt):
    learn(rt, INVENTORY, save(evidence=evidence(SLACK, NOTION)))
    [d] = rt.skills.store.drafts()
    rt.skills.dismiss(d["id"])
    assert rt.skills.store.drafts() == []
    inv = learn(rt, INVENTORY)[0]
    assert [(s["name"], s["kind"]) for s in inv["skills"]] == [(NAME, "dismissed")]
    assert refused(rt, save(evidence=evidence(SLACK, NOTION)))["refused"] == "dismissed"


def test_save_never_overwrites_a_skill_the_owner_edited(rt):
    learn(rt, INVENTORY, save(evidence=evidence(SLACK, NOTION)))
    [d] = rt.skills.store.drafts()
    # unedited, the learner may improve its own draft (same name, same id, next revision)
    inv = learn(rt, INVENTORY, {"tool": "skill_inventory", "args": {"name": NAME}})
    assert inv[0]["skills"][0]["yours"] is True and inv[1]["skill"]["instructions"] == d["instructions"]
    improved = d["instructions"].replace("Do not guess.", "Do not guess, and note the answer on the ticket.")
    out = learn(rt, INVENTORY, save(instructions=improved, evidence=evidence(STRIPE, NOTION)))[-1]
    assert out["ok"] and out["updated"] and out["id"] == d["id"] and rt.skills.store.get(d["id"])["revision"] == 2
    # the owner edits it: from then on it is the owner's
    rt.skills.edit(d["id"], {"instructions": improved + "\n\nThe owner's own line."})
    assert refused(rt, save(evidence=evidence(SLACK, NOTION)))["refused"] == "owner_edited"
    assert rt.skills.store.get(d["id"])["instructions"].endswith("The owner's own line.")
    assert learn(rt, INVENTORY)[0]["skills"][0]["yours"] is False
    out = learn(rt, INVENTORY, {"tool": "skill_inventory", "args": {"name": NAME}})[-1]
    assert out["ok"] is False and out["refused"] == "not_yours"


@pytest.mark.parametrize("change,code", [
    ({"instructions": "Too short to be a skill. " * 3}, "size"),
    ({"instructions": "word " * 260}, "size"),
    ({"instructions": ("a" * 40 + " ") * 80}, "size"),  # under 250 words, past 3,000 characters
    ({"description": "Short."}, "size"),
    ({"description": "x" * 301}, "size"),
    ({"name": "Refund_Shipping"}, "form"),
    ({"name": "r" * 65}, "size"),
    ({"scenarios": ["Intended use: a refund where the charge includes shipping.", "Not for equal amounts at all."]}, "scenarios"),
    ({"evidence": evidence(SLACK)}, "evidence_form"),
    ({"evidence": evidence(SLACK, NOTION) + [{"timestamp": "x", "app": "Slack"}]}, "evidence_form"),
])
def test_save_is_refused_when_the_size_limits_or_the_form_fail(rt, change, code):
    assert refused(rt, save(**{"evidence": evidence(SLACK, NOTION), **change}))["refused"] == code
    assert rt.skills.store.drafts() == []


def test_a_skill_keeps_no_private_identifier_or_occasion_specific_detail(rt):
    base = SAVE["instructions"]
    for extra, code in ((" Write to ops@orbitpay.dev first.", "private"), (" See https://admin.orbitpay.dev/orders.", "private"),
                        (" Never paste [CARD] values.", "private"), (" Run `curl` to check.", "code"),
                        (" For example ORD-20937.", "specifics"), (" Refund $129.00 at most.", "specifics")):
        assert refused(rt, save(instructions=base + extra, evidence=evidence(STRIPE, NOTION)))["refused"] == code, extra


# ---------------------------------------------------------------------------------------------- what the learner sees
def test_the_inventory_lists_every_kind_and_withholds_what_is_outside_the_learners_scope(rt):
    from .test_workflows import ScriptedDriver

    rt.agents.run_now("manual", driver=ScriptedDriver(rt))
    assert rt.agents.wait(30)["state"] == "complete"
    [w] = rt.catalog.workflows()
    rt.drafts.recorded = {w["title"]: {"skill": {"name": "handle-a-refund", "description": "Refund a customer's order.",
                                                 "instructions": "Steps."}}}
    rt.drafts.generate("skill", rt.catalog.owner_record(w), "sonnet")
    learn(rt, INVENTORY, save(evidence=evidence(SLACK, NOTION)))
    inv = learn(rt, INVENTORY)[0]
    assert sorted((s["kind"], s["name"]) for s in inv["skills"]) == [("from_workflow", "handle-a-refund"), ("learned", NAME)]
    rec = receipt(rt, inv)
    refs = {r["ref"] for r in rec["released"]}
    assert {e["ref"] for e in rt.skills.store.drafts()[0]["evidence"]} <= refs  # each listed skill cites its moments
    assert "withheld" in rec and rec["derived_from"]["skills"] == 2
    # a learned draft standing on a moment the learner cannot read now is not named to it (only counted)
    d = rt.skills.store.drafts()[0]
    d["evidence"][0]["ref"] = "frame:999999"
    rt.skills.store.put(d, by_learner=True)
    inv = learn(rt, INVENTORY)[0]
    assert [s["name"] for s in inv["skills"]] == ["handle-a-refund"] and "cannot see" in inv["note"]
    assert receipt(rt, inv)["withheld"] == {"count": 1, "by_reason": {"outside_scope": 1}}


# ---------------------------------------------------------------------------------------------- the owner decides
def test_installing_writes_only_into_the_folders_shown(rt, tmp_path):
    learn(rt, INVENTORY, save(evidence=evidence(SLACK, NOTION)))
    [d] = rt.skills.store.drafts()
    agents = tmp_path / "agents-home"
    (agents / ".codex").mkdir(parents=True)  # Codex is installed; Cursor is not
    shown = rt.skills.overview()["targets"]
    assert shown == [str(p) for p in skill_targets(agents)] == [str(agents / ".claude/skills"), str(agents / ".codex/skills")]
    before = set(files(rt.settings.home)) | set(files(agents))
    view = rt.skills.install(d["id"])
    written = [Path(p) for p in view["installed"]["paths"]]
    assert [str(p.parent.parent) for p in written] == shown
    added = (set(files(rt.settings.home)) | set(files(agents))) - before
    assert added == {*written, *(p.parent / ".memorylayer-skill.json" for p in written)}
    body = written[0].read_text()
    assert body.startswith(f"---\nname: {NAME}\n") and "Never issue a refund on your own" in body
    assert not any(e["quote"] in body for e in d["evidence"])  # the quotes stay in Memory Layer
    assert [x["state"] for x in view["installState"]] == ["matches", "matches"]
    assert json.loads((written[0].parent / ".memorylayer-skill.json").read_text()).keys() == {"learnedSkillId", "installedAt"}
    rec = rt.ledger.receipts.read(1, newest_first=True)[0]
    assert (rec["tool"], rec["client_id"], rec["skill_id"]) == ("install_skill", "owner", d["id"])
    assert "Never issue" not in json.dumps(rec)
    # an edit after installing shows the installed copy no longer matches; a folder holding another skill is never replaced
    rt.skills.edit(d["id"], {"description": "Pick the refund amount when shipping makes the charge and the order differ."})
    over = rt.skills.overview()
    assert [x["state"] for x in over["learned"][0]["installState"]] == ["differs", "differs"]
    assert [loc["state"] for loc in over["installed"][0]["locations"]] == ["differs", "differs"]
    (agents / ".claude/skills/other-skill").mkdir()
    with pytest.raises(ValueError, match="already has that name"):
        rt.skills.edit(d["id"], {"name": "other-skill"})


def test_the_skills_screen_over_the_control_api(rt, tmp_path):
    from .test_workflows import ScriptedDriver

    rt.agents.run_now("manual", driver=ScriptedDriver(rt))
    assert rt.agents.wait(30)["state"] == "complete"
    [w] = rt.catalog.workflows()
    rt.drafts.recorded = {w["title"]: {"skill": {"name": "handle-a-refund", "description": "Refunds.", "instructions": "Steps."}}}
    rt.drafts.generate("skill", rt.catalog.owner_record(w), "sonnet")
    learn(rt, INVENTORY, save(evidence=evidence(SLACK, NOTION)))
    c = TestClient(build_app(rt, "mlc_t"), base_url="http://127.0.0.1:7341", headers={"Authorization": "Bearer mlc_t"})
    assert TestClient(build_app(rt, "mlc_t")).get("/v1/skills").status_code == 401
    out = c.get("/v1/skills").json()
    [d] = out["learned"]
    assert d["name"] == NAME and d["yours"] is True and d["installState"] == [] and len(d["scenarios"]) == 3
    assert all(e["detail"] and e["quote"] in e["detail"] and e["window"] for e in d["evidence"])  # rendered from memory
    assert [(x["name"], x["workflowId"], x["workflowTitle"]) for x in out["fromWorkflows"]] == [("handle-a-refund", w["id"], w["title"])]
    lv = out["learner"]
    assert lv["available"] and lv["id"] == LEARNER and lv["on"] is False and lv["schedule"] == "every 6h" and lv["model"] == "haiku"
    assert lv["last_run"]["state"] == "finished" and lv["client_id"] == CLIENT
    assert c.post("/v1/skills/learner", json={"schedule": "every 12h"}).json()["schedule"] == "every 12h"
    assert c.post("/v1/skills/learner", json={"schedule": "sometimes"}).status_code == 400
    assert c.get("/v1/skills").json()["learner"]["on"] is False  # a schedule never switches it on
    assert out["installed"] == [] and out["dismissed"] == [] and out["removals"] == []
    assert c.post("/v1/skills/nope/install").status_code == 404
    assert c.post(f"/v1/skills/{d['id']}/edit", json={"name": "Bad Name"}).status_code == 400
    assert c.post(f"/v1/skills/{d['id']}/edit", content=b"[1]").status_code == 400
    e = c.post(f"/v1/skills/{d['id']}/edit", json={"expected_revision": 1, "description": "The owner's own words about it."}).json()
    assert e["yours"] is False and e["revision"] == 2 and e["editedAt"]
    inst = c.post(f"/v1/skills/{d['id']}/install").json()
    assert [Path(p).parent.parent for p in inst["installed"]["paths"]] == [tmp_path / "agents-home/.claude/skills"]
    assert c.get("/v1/skills").json()["installed"][0]["locations"][0]["state"] == "matches"
    assert c.post(f"/v1/skills/{d['id']}/dismiss").json() == {"dismissed": NAME, "id": d["id"]}
    out = c.get("/v1/skills").json()
    assert out["learned"] == [] and [x["name"] for x in out["dismissed"]] == [NAME]
    assert out["installed"][0]["locations"][0]["state"] == "draft_deleted"  # the installed copy is the owner's file
    assert c.post("/v1/demo/skills/replay").status_code == 404  # sandbox only


# ---------------------------------------------------------------------------------------------- Forget
def test_forget_of_a_day_a_quote_came_from_deletes_the_draft_down_to_the_bytes(rt, tmp_path):
    learn(rt, *translate(RECORDED["calls"], rt.clock), final=RECORDED["final"])  # the closing note names the skill
    [d] = rt.skills.store.drafts()
    copies = [Path(p) for p in rt.skills.install(d["id"])["installed"]["paths"]]
    skills = rt.settings.home / "skills"
    assert set(holding(skills, *PHRASES)) == {"learned.json"}
    # Forget of another day leaves it; the preview names it before a Forget of its day takes it
    assert rt.forget(at(-2, "00:00:00"), at(-2, "23:59:59")).get("stores", {}).get("skills") is None
    assert rt.skills.forget_preview(at(-2, "00:00:00"), at(-2, "23:59:59")) == []
    assert rt.skills.forget_preview(at(-3, "00:00:00"), at(-3, "23:59:59")) == [{"id": d["id"], "name": NAME}]
    assert forget_preview(rt, at(-3, "00:00:00"), at(-3, "23:59:59"))["skills"] == [{"id": d["id"], "name": NAME}]
    out = rt.forget(at(-3, "00:00:00"), at(-3, "23:59:59"))  # the Notion quote's day only
    assert out["stores"]["skills"] == {"learned_drafts_deleted": 1}
    assert rt.skills.store.drafts() == [] and holding(skills, *PHRASES) == {}
    # nowhere else under the data folder either (the routine log's labels and closing note were scrubbed); the day -4
    # quotes are still in memory.sqlite because that day was not forgotten
    assert holding(rt.settings.home, *PHRASES[:4]) == {}
    assert "skills" not in json.dumps(rt.ledger.receipts.read(1, newest_first=True)[0]["deleted"]["index"])
    over = rt.skills.overview()
    assert over["learned"] == [] and over["removals"][0]["reason"] == "forget" and over["removals"][0]["count"] == 1
    # the installed copies are the owner's files: untouched
    assert copies and all(p.exists() and b"Never issue a refund on your own" in p.read_bytes() for p in copies)
    assert [loc["state"] for loc in over["installed"][0]["locations"]] == ["draft_deleted"]
    # the forgotten moment can no longer be cited, and the installed copy's name stays the owner's
    assert refused(rt, save(name="refund-shipping-decision", evidence=evidence(SLACK, NOTION)))["refused"] == "quote_not_found"
    assert refused(rt, save(evidence=evidence(STRIPE, SLACK)))["refused"] == "name_taken"


def test_forget_drops_a_dismissed_name_with_its_evidence(rt):
    learn(rt, INVENTORY, save(evidence=evidence(SLACK, NOTION)))
    rt.skills.dismiss(rt.skills.store.drafts()[0]["id"])
    out = rt.forget(at(-4, "00:00:00"), at(-4, "23:59:59"))
    assert out["stores"]["skills"] == {"dismissed_names_dropped": 1}
    assert holding(rt.settings.home / "skills", NAME) == {}


def test_a_new_exclusion_deletes_a_draft_that_stood_on_it(tmp_path, monkeypatch):
    monkeypatch.delenv("MEMORYLAYER_POLICY", raising=False)
    rt = local_policy_rt(tmp_path / "home")
    learn(rt, INVENTORY, save(evidence=evidence(SLACK, NOTION)))
    assert len(rt.skills.store.drafts()) == 1
    edit_policy(rt, "    apps: [1Password, Keychain Access, Bitwarden, Passwords]", "    apps: [1Password, Keychain Access, Bitwarden, Passwords, Notion]")
    rep = rt.ingest_now()
    assert rep["purged"] > 0 and not rep["errors"]
    assert rt.skills.store.drafts() == [] and holding(rt.settings.home / "skills", *PHRASES) == {}
    assert rt.skills.store.removals()[-1]["reason"] == "excluded"


def test_retention_expiry_deletes_a_draft_whose_evidence_expired(tmp_path, monkeypatch):
    monkeypatch.delenv("MEMORYLAYER_POLICY", raising=False)
    rt = local_policy_rt(tmp_path / "home")
    learn(rt, INVENTORY, save(evidence=evidence(SLACK, NOTION)))
    edit_policy(rt, "retention_days: 30", "retention_days: 4")  # the Slack quote's day (4 days ago) expires
    rt.ingest_now()
    assert rt.skills.store.drafts() == [] and rt.skills.store.removals()[-1]["reason"] == "expired"


# ---------------------------------------------------------------------------------------------- the sandbox
def test_the_sandbox_replays_the_recorded_run_and_shows_a_learned_skill_with_its_evidence(tmp_path, monkeypatch):
    monkeypatch.delenv("MEMORYLAYER_POLICY", raising=False)
    home = tmp_path / "home"
    s = Settings(home=home, host="127.0.0.1", port=7341, capture_url="http://capture", capture_key="k", notify=False, demo=True)
    rt = build_runtime(s, clock=lambda: NOW, capture=fixture_capture(now=NOW, extra=(WEEK_FIXTURE,)))
    rt.ingest_now()
    c = TestClient(build_app(rt, "mlc_t"), base_url="http://127.0.0.1:7341", headers={"Authorization": "Bearer mlc_t"})
    assert c.post("/v1/demo/skills/replay", json={"pace": "fast"}).status_code == 400
    started = c.post("/v1/demo/skills/replay", json={"pace": 0}).json()
    assert started["id"] == LEARNER
    rt.routines.wait(LEARNER, 15)
    out = c.get("/v1/skills").json()
    [d] = out["learned"]
    assert d["name"] == NAME and len({e["timestamp"][:10] for e in d["evidence"]}) == 2
    assert all(e["detail"] for e in d["evidence"])
    last = out["learner"]["last_run"]
    assert last["state"] == "finished" and last["driver"] == "replay" and last["model"] is None and last["calls"] == 4
    assert out["targets"] == [str(home / "agent-home/.claude/skills")]  # the sandbox installs into its own folder
    # replaying again starts from no learned drafts
    c.post("/v1/demo/skills/replay", json={"pace": 0})
    rt.routines.wait(LEARNER, 15)
    assert [x["name"] for x in c.get("/v1/skills").json()["learned"]] == [NAME]
