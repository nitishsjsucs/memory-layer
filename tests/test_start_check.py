"""One check at the routines board: every start (the schedule, the general routes, a feature's own route) and every
switch-on passes `Routines.check`, so no route gets round a feature's rule. These tests go through the general routes,
/v1/routines/{rid}/start and /v1/routines/{rid}/switch, which know nothing of any feature."""

from __future__ import annotations

import pytest

from memoryd.assistant.service import DISCLOSURE

from .test_assistant import make_box, reads_the_mark
from .test_automate import api, approved
from .test_automate import rt as automate_rt  # noqa: F401 - the automations runtime, as a fixture
from .test_locked import sandbox  # noqa: F401 - a data folder with one owner routine, as a fixture


def refused(r, code: str, status: int = 409) -> str:
    assert r.status_code == status and r.json()["code"] == code, r.text
    assert r.json()["error"]  # a sentence for the owner
    return r.json()["error"]


def test_the_assistant_starts_only_from_a_question_in_its_panel(tmp_path, monkeypatch):
    monkeypatch.delenv("MEMORYLAYER_POLICY", raising=False)
    b = make_box(tmp_path, on=False)
    c, rt = b.c, b.rt
    assert "panel" in refused(c.post("/v1/routines/assistant/switch", json={"on": True}), "disclosure")
    assert rt.routines.is_on("assistant") is False
    refused(c.post("/v1/routines/assistant/start"), "question_only")
    assert c.post("/v1/assistant/ask", json={"question": "x"}).json()["code"] == "off"  # not when switched off

    assert c.post("/v1/assistant/settings", json={"on": True, "disclosure": DISCLOSURE}).json()["on"] is True
    refused(c.post("/v1/routines/assistant/start"), "question_only")  # switched on, still never by the general route
    rt.routines.configure("assistant", schedule="every 1h")
    assert rt.routines.tick() is None  # nor by the schedule
    assert b.script.tokens == []

    b.ask("When is the renewal due?", plan=reads_the_mark)  # a question in its panel starts it
    assert len(b.script.tokens) == 1
    assert c.post("/v1/routines/assistant/switch", json={"on": False}).status_code == 200  # off is always allowed
    assert c.post("/v1/assistant/ask", json={"question": "And now?"}).json()["code"] == "off"


def test_an_automation_whose_access_ended_cannot_be_switched_on_or_started_by_any_route(automate_rt):  # noqa: F811
    rt = automate_rt
    aid, _ = approved(rt)
    c = api(rt)
    consent = rt.automations.meta(aid)["consent_id"]
    assert c.post(f"/v1/consent/{consent}/revoke").json()["status"] == "revoked"  # Agents > End access
    why = refused(c.post(f"/v1/routines/{aid}/switch", json={"on": True}), "access_ended")
    assert "ended this automation's access on Agents" in why and rt.routines.is_on(aid) is False
    refused(c.post(f"/v1/routines/{aid}/start"), "access_ended")
    refused(c.post(f"/v1/automations/{aid}/switch", json={"on": True}), "access_ended")  # its own routes: the same check
    refused(c.post(f"/v1/automations/{aid}/run"), "access_ended")
    assert aid not in rt.routines.running()


def test_the_team_agents_start_only_from_what_the_owner_picked(tmp_path, monkeypatch):
    monkeypatch.delenv("MEMORYLAYER_POLICY", raising=False)
    b = make_box(tmp_path, on=False)
    assert "teammate's item" in refused(b.c.post("/v1/routines/team-learn/start"), "needs_item")
    assert "project" in refused(b.c.post("/v1/routines/team-digest/start"), "needs_item")
    assert b.script.tokens == []


def test_nothing_starts_while_memory_is_paused(sandbox):  # noqa: F811
    rt, c, driver = sandbox["rt"], sandbox["c"], sandbox["driver"]
    assert c.post("/v1/pause", json={"minutes": 15}).status_code == 200
    assert "paused" in refused(c.post("/v1/routines/hourly-check/start"), "paused").lower()
    refused(c.post("/v1/workflows/agents/run", json={}), "paused")  # a feature's own route: the same check
    assert rt.routines.tick() is None and driver.runs == 0
    assert c.post("/v1/routines/hourly-check/switch", json={"on": True}).status_code == 200  # a switch is the owner's choice
    assert c.post("/v1/resume").status_code == 200
    assert c.post("/v1/routines/hourly-check/start").status_code == 200
    rt.routines.wait("hourly-check", 10)
    assert driver.runs == 1


@pytest.mark.parametrize("rid", ["hourly-check", "workflow-discover"])
def test_a_refusal_names_its_rule_and_status_says_why_on_the_general_route(sandbox, rid):  # noqa: F811
    rt, c = sandbox["rt"], sandbox["c"]
    rt.ledger.pause.pause(rt.clock(), 5)
    r = c.post(f"/v1/routines/{rid}/start")
    refused(r, "paused")
    assert c.get("/v1/routines").json()["paused"] is True
