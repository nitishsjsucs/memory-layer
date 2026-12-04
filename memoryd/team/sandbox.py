"""The sandbox's team (memoryd dev only): two invented teammates at Orbit, a space, and their shared items.

`ensure_team` runs when the sandbox starts and does its work once (the marker is `<home>/sandbox-team/sample.json`):
- each teammate gets a real identity and a home of their own under `<home>/sandbox-team/<key>/team`, a TeamService
  whose "catalog" is their part of `fixtures/team_sample.json` (no receipts, no events: they are not the owner);
- Nina creates the space in `<home>/team-space`, the owner (Jordan Avery, unless they already have an identity) and
  Tomas join, and everyone pins everyone;
- the teammates share their items through the real path (preview, confirm, seal), and the owner scans, so the owner's
  Memory Layer verifies and opens them exactly as it would a real teammate's.
A restart finds the marker and changes nothing.

The demo triggers (`/v1/demo/team/…`) act as a teammate (`publish_next`, `withdraw_one`) or replay the sample
suggestion run (`run_recorded`, `fixtures/team_suggest_run.json`, written by hand, not recorded from a model: its `made`
field says so) through a scripted driver that calls the same tools,
with the same checks and receipts, as a real run. Everything here is invented sample data.

Shared project context (`ensure_projects`, once, marker `<home>/sandbox-team/projects.json`): the owner's sample project
"Refunds policy" (its definition is the owner's, on this machine only), Nina's status and Tomas's handoff to the owner
for it, published through the real share path and scanned in. Its triggers: Nina's decision arriving
(`publish_decision`), the project agent's hand-written sample run (`run_digest`, `fixtures/team_digest_run.json`,
replayed through `DigestScript`), the owner's Share of the draft it leaves (`publish_draft`: the same preview, confirm
token and seal as the owner's press), and an outside agent asking team_context (`ask_team_context`).
"""

from __future__ import annotations

import json
import logging
from datetime import timedelta
from pathlib import Path

from ..db import iso
from ..files import read_json, secure_dir, write_json
from ..routines import Outcome
from .library import item_title
from .service import TeamError, TeamService

log = logging.getLogger(__name__)

FIXTURES = Path(__file__).resolve().parent.parent.parent / "fixtures"
SAMPLE = FIXTURES / "team_sample.json"
RUN = FIXTURES / "team_suggest_run.json"
DIGEST_RUN = FIXTURES / "team_digest_run.json"


def _sample() -> dict:
    return json.loads(SAMPLE.read_text(encoding="utf-8"))


def _root(rt) -> Path:
    return rt.settings.home / "sandbox-team"


def _marker(rt) -> Path:
    return _root(rt) / "sample.json"


def teammate(rt, member: dict) -> TeamService:
    """One invented teammate's own Memory Layer: their team folder, and their sample workflows and skills as the catalog."""
    workflows = {w["id"]: w for w in member.get("workflows") or []}
    skills = member.get("skills") or {}
    return TeamService(_root(rt) / member["key"] / "team", clock=lambda: rt.clock(), workflow=workflows.get,
                       workflows=lambda: list(workflows.values()), skill=skills.get, owner_record=lambda w: w)


def _share(svc: TeamService, space: str, spec: dict) -> dict:
    p = svc.preview(space, spec["source"], spec.get("options"))
    out = svc.share(space, spec["source"], spec.get("options"), confirm=p["confirm"])
    return {"item_id": out["item_id"], "kind": out["kind"], "title": item_title(p["body"])}


def ensure_team(rt) -> dict | None:
    """Create the sandbox team, and its sample project, once. Never stops the sandbox from starting: a failure is
    logged and nothing more."""
    try:
        record = create_team(rt)
        ensure_projects(rt)
        return record
    except Exception as e:  # noqa: BLE001 - the sandbox serves without its sample team rather than not at all
        log.warning("sandbox team not created: %s", e)
        return None


def create_team(rt) -> dict:
    """The sandbox team: created on the first start, the marker's record on every later one."""
    marker = _marker(rt)
    done = read_json(marker, None)
    if done:
        return done
    sample = _sample()
    secure_dir(_root(rt))
    owner = rt.team
    if owner.identity() is None:
        owner.create_identity(sample["owner"]["name"])
    mates = {m["key"]: (m, teammate(rt, m)) for m in sample["members"]}
    for m, svc in mates.values():
        if svc.identity() is None:
            svc.create_identity(m["name"])
    first, *others = list(mates.values())
    folder = rt.settings.home / "team-space"
    if (folder / "team.json").exists():  # a first start that stopped half-way: carry on in the same space
        space = first[1].join_space(folder)["id"]
    else:
        space = first[1].create_space(folder, sample["space"]["name"])["id"]
    owner.join_space(folder)
    for _, svc in others:
        svc.join_space(folder)
    everyone = [owner] + [svc for _, svc in mates.values()]
    ids = [svc.identity()["member_id"] for svc in everyone]
    for svc, me in zip(everyone, ids):
        for mid in ids:
            if mid != me:
                svc.pin(space, mid)
    record = {"space": space, "folder": str(folder), "owner": ids[0], "members": {}, "items": []}
    for key, (m, svc) in mates.items():
        record["members"][key] = {"name": m["name"], "member_id": svc.identity()["member_id"]}
        done_before = {(s["kind"], (s.get("source") or {}).get("id")): s for s in svc.shared(space)}
        for spec in m.get("share") or []:
            prior = done_before.get((spec["source"]["kind"], spec["source"]["id"]))
            out = ({"item_id": prior["id"], "kind": prior["kind"], "title": prior["title"]} if prior
                   else _share(svc, space, spec))
            record["items"].append({"member": key, "demo": spec.get("demo"), **out})
    owner.scan(space)
    write_json(marker, record)
    return record


def publish_next(rt) -> dict:
    """A teammate publishes the next sample item (the owner sees it on their next scan)."""
    record = create_team(rt)
    sample = _sample()
    published = {(i["member"], i.get("source_id")) for i in record.get("later") or []}
    for m in sample["members"]:
        for spec in m.get("later") or []:
            if (m["key"], spec["source"]["id"]) in published:
                continue
            out = _share(teammate(rt, m), record["space"], spec)
            record.setdefault("later", []).append({"member": m["key"], "source_id": spec["source"]["id"], **out})
            record["items"].append({"member": m["key"], **out})
            write_json(_marker(rt), record)
            return {"member": m["name"], "item_id": out["item_id"], "title": out["title"]}
    raise ValueError("The sample teammates have published everything they have.")


def withdraw_one(rt, item_id: str | None = None) -> dict:
    """A teammate withdraws one of their items: the one named, or the newest they still share."""
    record = create_team(rt)
    sample = {m["key"]: m for m in _sample()["members"]}
    live = [i for i in record["items"] if not i.get("withdrawn")]
    hits = [i for i in live if not item_id or i["item_id"] == item_id]
    if not hits:
        raise TeamError("No sample teammate shares that item.", 404)
    item = hits[-1]
    m = sample[item["member"]]
    teammate(rt, m).withdraw(item["item_id"])
    item["withdrawn"] = True
    write_json(_marker(rt), record)
    return {"member": m["name"], "item_id": item["item_id"], "title": item.get("title")}


# ---------------------------------------------------------------------------------------------- the sample suggestion run
class ScriptedDriver:
    """Replays a sample run's tool calls in-process with the run's own token: the same tools, checks and receipts as a
    real run, and no model. `{workflow_id}` and `{item_id}` in the arguments are the pair the owner chose."""

    name = "replay"

    def __init__(self, gate, calls: list[dict], final: str | None, fill: dict[str, str]):
        self.gate, self.calls, self.final, self.fill = gate, calls, final, fill

    def available(self) -> str | None:
        return None

    def _fill(self, v):
        if isinstance(v, dict):
            return {k: self._fill(x) for k, x in v.items()}
        if isinstance(v, list):
            return [self._fill(x) for x in v]
        if isinstance(v, str) and v.startswith("{") and v.endswith("}") and v[1:-1] in self.fill:
            return self.fill[v[1:-1]]
        return v

    def run(self, s) -> Outcome:
        from ..tools import dispatch

        for c in self.calls:
            if s.stop.is_set():
                return Outcome("stopped")
            args = self._fill(c["args"])
            s.on_call(c["tool"], args)
            try:
                out = dispatch(self.gate, s.token, c["tool"], args, strict=True, listed=True)
            except KeyError:
                s.on_result(c["tool"], False, f"unknown tool {c['tool']}", {})
                continue
            ok = not (isinstance(out, dict) and (out.get("ok") is False or out.get("decision") in ("deny", "error")))
            s.on_result(c["tool"], ok, (out or {}).get("error") if isinstance(out, dict) and not ok else None, {})
        return Outcome("finished", self.final)


def recorded_driver(rt, workflow_id: str, item_id: str) -> ScriptedDriver:
    rec = json.loads(RUN.read_text(encoding="utf-8"))
    return ScriptedDriver(rt.gate, rec["calls"], rec.get("final"), {"workflow_id": workflow_id, "item_id": item_id})


def _default_pair(rt) -> tuple[str, str]:
    record = create_team(rt)
    wf = [w for w in rt.catalog.workflows() if not w.get("archived") and "refund" in (w.get("title") or "").lower()]
    reviewed = [w for w in wf if w.get("reviewStatus") == "reviewed"]
    if not reviewed:
        raise ValueError("Mark your refund workflow as reviewed first (replay the workflow agents if it is not there yet).")
    item = next((i for i in record["items"] if i.get("demo") == "refund" and not i.get("withdrawn")), None)
    if item is None or rt.team.library.find(item["item_id"]) is None:
        raise ValueError("Nina's refund workflow is not in your team library. Press Scan now.")
    return reviewed[0]["id"], item["item_id"]


def run_recorded(rt, workflow_id: str | None = None, item_id: str | None = None) -> dict:
    """Start the team learning agent on a pair (your refund workflow and Nina's by default) with the sample run's calls."""
    from .api import start_suggestions

    if not workflow_id or not item_id:
        dw, di = _default_pair(rt)
        workflow_id, item_id = workflow_id or dw, item_id or di
    return start_suggestions(rt, workflow_id, item_id, driver=recorded_driver(rt, workflow_id, item_id))


# ---------------------------------------------------------------------------------------------- the sample project
def _projects_marker(rt) -> Path:
    return _root(rt) / "projects.json"


def _note(svc: TeamService, space: str, note: dict) -> dict:
    return _share(svc, space, {"source": {"kind": "note", **note}})


def ensure_projects(rt) -> dict:
    """The owner's sample project and the teammates' first notes for it: created on the first start, the marker's
    record on every later one."""
    marker = _projects_marker(rt)
    done = read_json(marker, None)
    if done:
        return done
    record = create_team(rt)
    sample = _sample()
    owner = rt.team
    p = owner.projects.named(sample["project"]["name"]) or owner.projects.create(sample["project"])
    out = {"project_id": p["id"], "notes": [], "later": []}
    for m in sample["members"]:
        svc = teammate(rt, m)
        before = {(s.get("source") or {}).get("type") for s in svc.shared(record["space"]) if s["kind"] == "note"}
        for note in m.get("notes") or []:
            if note["type"] in before:  # a first start that stopped half-way already shared it
                continue
            out["notes"].append({"member": m["key"], "type": note["type"], **_note(svc, record["space"], note)})
    owner.scan(record["space"])
    write_json(marker, out)
    return out


def publish_decision(rt) -> dict:
    """A teammate publishes the sample decision for the sample project, and the owner's Memory Layer scans it in."""
    record, notes = create_team(rt), ensure_projects(rt)
    sent = {(i["member"], i["type"]) for i in notes.get("later") or []}
    for m in _sample()["members"]:
        for note in m.get("notes_later") or []:
            if (m["key"], note["type"]) in sent:
                continue
            got = _note(teammate(rt, m), record["space"], note)
            notes.setdefault("later", []).append({"member": m["key"], "type": note["type"], **got})
            write_json(_projects_marker(rt), notes)
            scan = rt.team.scan(record["space"])
            return {"member": m["name"], "item_id": got["item_id"], "type": note["type"], "project": note["project"],
                    "added": scan["added"]}
    raise ValueError("The sample teammates have published every note they have.")


class DigestScript(ScriptedDriver):
    """Replays the hand-written sample run of the project agent. A citation {find, app} is filled in, as a model would
    copy it, from the moments this run's own project_moments calls returned (their time and app). One marked `outside`
    names a moment the run never read: it is looked up in the owner's index here, in the sandbox, only to build the
    citation, and memoryd's check then drops it like any citation outside the project. Nothing is released by that."""

    def __init__(self, gate, calls: list[dict], final: str | None, index):
        super().__init__(gate, calls, final, {})
        self.index = index
        self.read: list[dict] = []

    def _cite(self, c):
        if not isinstance(c, dict) or "find" not in c:
            return c
        want, app = str(c["find"]).lower(), c.get("app")
        for it in self.read:
            if it.get("app") == app and want in (it.get("text") or "").lower():
                return {"timestamp": it["time"], "app": it["app"]}
        if c.get("outside") and self.index is not None:
            now = self.gate.clock()
            for m in reversed(self.index.read_window(None, now - timedelta(days=8), now).moments):
                if (m.app or "") == app and want in (m.text or "").lower():
                    return {"timestamp": iso(m.ts), "app": m.app}
        return {"timestamp": "2000-01-01T00:00:00+00:00", "app": app or "?"}  # names nothing: memoryd drops the bullet

    def run(self, s) -> Outcome:
        from ..tools import dispatch

        for c in self.calls:
            if s.stop.is_set():
                return Outcome("stopped")
            args = c["args"]
            if c["tool"] == "project_draft":
                args = {**args, "bullets": [{**b, "cites": [self._cite(x) for x in b.get("cites") or []]} for b in args.get("bullets") or []]}
            s.on_call(c["tool"], args)
            try:
                out = dispatch(self.gate, s.token, c["tool"], args, strict=True, listed=True)
            except KeyError:
                s.on_result(c["tool"], False, f"unknown tool {c['tool']}", {})
                continue
            if c["tool"] == "project_moments" and isinstance(out, dict):
                self.read += out.get("items") or []
            ok = not (isinstance(out, dict) and (out.get("ok") is False or out.get("decision") in ("deny", "error")))
            s.on_result(c["tool"], ok, (out or {}).get("error") if isinstance(out, dict) and not ok else None, {})
        return Outcome("finished", self.final)


def digest_driver(rt) -> DigestScript:
    rec = json.loads(DIGEST_RUN.read_text(encoding="utf-8"))
    return DigestScript(rt.gate, rec["calls"], rec.get("final"), rt.index)


def _sample_project(rt) -> str:
    pid = ensure_projects(rt)["project_id"]
    if rt.team.projects.get(pid) is None:
        raise TeamError("The sample project was deleted. Add a project named “Refunds policy” to try this again.", 404)
    return pid


def run_digest(rt, project_id: str | None = None) -> dict:
    """Start the project agent on a project (the sample project by default) with the hand-written sample run."""
    from .projects_api import start_digest

    return start_digest(rt, project_id or _sample_project(rt), driver=digest_driver(rt))


def publish_draft(rt, draft_id: str | None = None) -> dict:
    """Act as the owner pressing Share on a draft (the newest of the sample project by default): the same preview,
    confirm token and seal, so the note's record keeps the draft's citations for Forget."""
    from .projects_api import draft_source

    if draft_id is None:
        drafts = rt.team.digest.drafts(_sample_project(rt))
        if not drafts:
            raise ValueError("There is no draft yet: ask for one first.")
        draft_id = drafts[0]["id"]
    dr = rt.team.digest.get(draft_id)
    if dr is None:
        raise TeamError("No draft with that id.", 404)
    src = draft_source(dr)
    p = rt.team.preview(None, src)
    out = rt.team.share(None, src, confirm=p["confirm"])
    return {**out, "draft_id": dr["id"]}


def ask_team_context(rt, agent: str = "claude_desktop") -> dict:
    """A sample outside agent asks team_context for the sample project's decisions. The first ask waits for the owner's
    consent (team_context is requestable, never granted by default); ask again once it is approved."""
    name = _sample()["project"]["name"]
    return rt.demo_agent(agent, "team_context", {"purpose": "team_context", "project": name, "kinds": ["decision"]})
