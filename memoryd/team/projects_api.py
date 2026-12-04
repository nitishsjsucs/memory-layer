"""The Projects screen's Control API (docs/control-api.md, "Projects"): the owner's projects, the notes teammates
published for them, the project agent's drafts, and the owner's press that starts that agent. Registered by
team/api.py with its own `route` (console token, JSON body, errors as {error} with a status).

Reads change nothing: no route publishes, scans, starts a run or writes a receipt as a side effect of a read. No route
here reads a moment on behalf of a team item: a teammate's note is shown as the library holds it, and the only moment
references a route returns are a draft's own citations, to the owner (the console opens them on the Memory screen,
under the owner's own view).
"""

from __future__ import annotations

from ..db import iso
from ..own_agents import is_own
from ..routines import Outcome
from . import projects as _projects
from .digest import note_text
from .library import summary

ROUTINE = "team-digest"
CLIENT = "ml_team_digest"
PURPOSE = "team_digest"


# ---------------------------------------------------------------------------------------------- notes for a project
def _note(e: dict) -> dict:
    n = e["content"].get("note") or {}
    return {**summary(e), "type": n.get("type"), "state": n.get("state"), "to": n.get("to"), "text": n.get("text") or ""}


def _for_owner(to: str | None, owner: str | None) -> bool:
    """A handoff is the owner's when it names them: their full name or their first name, case aside."""
    if not to or not owner:
        return False
    t, o = " ".join(to.split()).casefold(), " ".join(owner.split()).casefold()
    return t == o or t == o.split(" ")[0]


def project_notes(team, name: str) -> dict:
    """The notes the library holds for one project name: the latest status of each member (the owner's included),
    every decision, the handoffs addressed to the owner and the ones the owner wrote, each newest first."""
    ident = team.identity()
    owner = ident["name"] if ident else None
    notes = [_note(e) for e in team.library.entries()
             if e.get("kind") == "note" and ((e["content"].get("note") or {}).get("project") or "").casefold() == name.casefold()]
    notes.sort(key=lambda n: (n.get("created") or "", n["id"]), reverse=True)
    latest: dict[str, dict] = {}
    for n in notes:
        if n["type"] == "status":
            latest.setdefault(n["author"], n)  # newest first: the first one seen is the member's latest
    return {"statuses": list(latest.values()), "decisions": [n for n in notes if n["type"] == "decision"],
            "handoffs": [n for n in notes if n["type"] == "handoff" and not n["own"] and _for_owner(n.get("to"), owner)],
            "sent": [n for n in notes if n["type"] == "handoff" and n["own"]]}


def _teammate_projects(team) -> set[str]:
    return {(e["content"].get("note") or {}).get("project") or "" for e in team.library.entries()
            if e.get("kind") == "note" and not e.get("own")} - {""}


# ---------------------------------------------------------------------------------------------- views
def _shown(rt):
    """These views describe; they release nothing. While the policy file is invalid they describe the last valid file
    (None if memoryd started locked): the project agent does not start then (the routines board refuses it)."""
    return rt.shown_policy()


def _digest_grant(rt):
    pol = _shown(rt)
    return pol.grants.get(CLIENT, {}).get(PURPOSE) if pol else None


def readers(rt) -> dict:
    """Which of the owner's agents can read team content, and through what: a standing grant with `team_items`, or an
    approved request for a purpose whose grant has it. Memory Layer's own agents are not counted (none reads it)."""
    pol, now = _shown(rt), rt.clock()
    if pol is None:
        return {"agents": [], "requestable": []}
    out = []
    for cid, c in sorted(rt.clients.list().items()):
        if is_own(cid) or c.get("status") != "active":
            continue
        via = [{"purpose": p, "team_items": g.team_items, "via": "policy"} for p, g in sorted(pol.grants.get(cid, {}).items())
               if g.team_items]
        for x in rt.ledger.consent.active_for(cid, now):
            g = rt.ledger.consent.grant_of(x)
            if g.team_items:
                via.append({"purpose": x["purpose"], "team_items": g.team_items, "via": "consent", "expires_at": x.get("expires_at")})
        if via:
            out.append({"id": cid, "name": c.get("display_name", cid), "purposes": via})
    requestable = sorted(p for p, g in pol.consent_grants.items() if g.team_items)
    return {"agents": out, "requestable": requestable}


def digest_info(rt) -> dict | None:
    """The project agent as the first-use disclosure states it: what its access releases, to which model, and whether
    it (or another of memoryd's agents) is running now."""
    try:
        r = rt.routines.get(ROUTINE)
    except KeyError:
        return None
    g = _digest_grant(rt)
    busy = rt.routines.busy()
    return {"routine": ROUTINE, "model": rt.routines.model_for(r.switch), "running": ROUTINE in rt.routines.running(),
            "busy": _holder(rt, busy) if busy else None,
            "access": None if g is None else {"max_items": g.max_items, "max_chars": g.max_chars, "lookback_hours": g.max_lookback_hours,
                                              "fields": list(g.fields), "masked": list(g.redact)}}


def _holder(rt, busy: str) -> str:
    try:
        return rt.routines.get(busy).name
    except KeyError:
        return f"The {busy} routines"


def _week(rt, p: dict) -> dict | None:
    pol = _shown(rt)
    if rt.index is None or pol is None:
        return None
    return _projects.week_counts(rt.index, p, rt.clock(), _digest_grant(rt), pol.ingest.exclude)


def project_view(rt, p: dict, *, full: bool = False) -> dict:
    team = rt.team
    notes = project_notes(team, p["name"])
    out = {**p, "scope": _projects.describe(p), "week": _week(rt, p),
           "counts": {"statuses": len(notes["statuses"]), "decisions": len(notes["decisions"]), "handoffs": len(notes["handoffs"]),
                      "drafts": len(team.digest.drafts(p["id"]))}}
    if full:
        out.update(notes=notes, drafts=team.digest.drafts(p["id"]), run=run_view(rt, p["id"]))
    return out


def projects_view(rt) -> dict:
    team = rt.team
    mine = team.projects.list()
    names = {p["name"].casefold() for p in mine}
    ident = team.identity()
    return {"projects": [project_view(rt, p) for p in mine],
            "unmatched": sorted(n for n in _teammate_projects(team) if n.casefold() not in names),
            "identity": {"name": ident["name"]} if ident else None, "spaces": len(team.spaces()),
            "readers": readers(rt), "digest": digest_info(rt)}


def run_view(rt, project_id: str) -> dict | None:
    """The last run for a project: the store's record, with how the routine's run ended when the record could not say
    (Claude Code missing, a slot taken between the check and the start)."""
    run = rt.team.digest.run(project_id)
    if run is None:
        return None
    last = rt.routines.log.last(ROUTINE)
    mine = last if last and (last.get("started_at") or "") >= (run.get("started_at") or "") else None
    if run.get("state") in ("starting", "running") and ROUTINE not in rt.routines.running() and mine and mine["state"] != "running":
        run.update(state=mine["state"], finished_at=mine.get("finished_at"), error=mine.get("error"))
    run["driver"] = mine.get("driver") if mine else None
    run["model"] = mine.get("model") if mine else None
    return run


# ---------------------------------------------------------------------------------------------- the project agent
def kickoff(p: dict) -> str:
    """The run's first message: the project's id and name only (the owner's own words; nothing from memory)."""
    return (f"The owner asked for a status draft for their project {p['id']}, named “{p['name']}”. Read its moments with "
            f"project_moments, then submit one draft with project_draft.")


class BoundDigest:
    """Wraps the routine's driver so the run's token is bound to the owner's chosen project from the first call to the
    last, and the project's run record says how the run ended."""

    def __init__(self, inner, digest, project_id: str):
        self.inner, self.digest, self.project_id = inner, digest, project_id
        self.name = inner.name

    def available(self):
        return self.inner.available()

    def run(self, s) -> Outcome:
        self.digest.bind(s.token, self.project_id)
        out = None
        try:
            out = self.inner.run(s)
            return out
        finally:
            ended = "failed" if out is None else "stopped" if s.stop.is_set() and out.ended != "timed_out" else out.ended
            self.digest.unbind(s.token, ended, None if out is None else out.error)


def start_digest(rt, project_id: str, driver=None) -> dict:
    """The owner's press: start the project agent for one of their projects."""
    busy = rt.routines.busy()
    if busy:
        raise ValueError(f"{_holder(rt, busy)} is running; start this when it has finished")
    p = rt.team.projects.require(project_id)
    rt.team.digest.begin(p["id"])
    inner = driver or rt.routines.driver_factory()
    try:
        view = rt.routines.start(ROUTINE, "manual", kickoff=kickoff(p), driver=BoundDigest(inner, rt.team.digest, p["id"]),
                                 via="projects")
    except ValueError as e:
        rt.team.digest._set_run(p["id"], state="failed", finished_at=iso(rt.clock()), error=str(e))
        raise
    return {"run": run_view(rt, p["id"]), "routine": view}


def draft_source(dr: dict) -> dict:
    """The share source a draft starts as: a status note for its project, its text one line per bullet. The console
    lets the owner change any of it in the share dialog; `draft` ties the shared note to the draft's citations."""
    return {"kind": "note", "type": "status", "project": dr["project"], "state": dr["state"], "text": note_text(dr), "draft": dr["id"]}


# ---------------------------------------------------------------------------------------------- routes
def register_projects(route, rt) -> None:
    team = rt.team

    def project(request) -> dict:
        return team.projects.require(request.path_params["pid"])

    def draft(request) -> dict:
        p = project(request)
        dr = team.digest.get(request.path_params["did"])
        if dr is None or dr["project_id"] != p["id"]:
            raise _projects.ProjectError("No draft with that id for this project.", 404)
        return dr

    @route("/v1/team/projects", ["GET", "POST"])
    def projects(request, body):
        if request.method == "GET":
            return projects_view(rt)
        return project_view(rt, team.projects.create(body))

    @route("/v1/team/projects/{pid}", ["GET", "POST", "DELETE"])
    def one(request, body):
        if request.method == "GET":
            return project_view(rt, project(request), full=True)
        if request.method == "POST":
            return project_view(rt, team.projects.update(request.path_params["pid"], body))
        p = team.projects.delete(request.path_params["pid"])
        return {"deleted": p["id"], "drafts_removed": team.digest.drop_project(p["id"])}

    @route("/v1/team/projects/{pid}/draft", ["POST"])
    def ask_draft(request, body):
        return start_digest(rt, project(request)["id"])

    @route("/v1/team/projects/{pid}/drafts/{did}", ["GET", "POST", "DELETE"])
    def one_draft(request, body):
        dr = draft(request)
        if request.method == "GET":
            return {**team.digest.view(dr), "source": draft_source(dr)}
        if request.method == "POST":
            out = team.digest.edit(dr["id"], state=body.get("state"), bullets=body.get("bullets"))
            return {**out, "source": draft_source(team.digest.get(dr["id"]))}
        return team.digest.discard(dr["id"])

    if getattr(rt.settings, "demo", False):
        from . import sandbox

        @route("/v1/demo/team/decision", ["POST"])
        def demo_decision(request, body):
            """A teammate publishes the sample decision for the sample project; the owner's Memory Layer scans it in."""
            return sandbox.publish_decision(rt)

        @route("/v1/demo/team/draft", ["POST"])
        def demo_draft(request, body):
            """Replay the hand-written sample run of the project agent: the same tools, checks and receipts, no model.
            `sample` says how the run was made, from its fixture (memoryd/samples.py)."""
            from ..samples import for_settings

            return {**sandbox.run_digest(rt, body.get("project_id")), "sample": for_settings(rt.settings, sandbox.DIGEST_RUN)}

        @route("/v1/demo/team/draft/publish", ["POST"])
        def demo_draft_publish(request, body):
            """Act as the owner pressing Share on the newest sample draft: the same preview, confirm token and seal."""
            return sandbox.publish_draft(rt, body.get("draft_id"))

        @route("/v1/demo/team/context", ["POST"])
        def demo_context(request, body):
            """A sample outside agent asks team_context for the sample project's decisions (consent first, as always)."""
            return sandbox.ask_team_context(rt, body.get("agent") or "claude_desktop")
