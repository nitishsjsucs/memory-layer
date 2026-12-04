"""The Team screen's Control API (docs/control-api.md, "Team"): routes over `rt.team`, registered by control.py. The
Projects screen's routes live in projects_api.py and are registered from here, with the same `route`.

Every route needs the console token. Reads change nothing: no route shares, pins, withdraws, scans or writes a receipt
as a side effect of a read (tests/test_team_learning.py reads every one and compares the bytes on disk). The suggestion
agent is started here (`start_suggestions`): the owner's press names one workflow and one teammate's item, and the
run's token is bound to that pair for exactly the length of the run.
"""

from __future__ import annotations

import hmac
import json
import threading
from functools import wraps

import anyio
from starlette.requests import Request
from starlette.responses import JSONResponse

from ..control import bearer, typed_refusal
from ..policy import PolicyLocked
from ..routines.board import StartRefused
from ..db import iso
from ..routines import Outcome
from ..workflows.catalog import ANSWERS_HEADER, CatalogError
from . import compare as _compare
from .projection import ProjectionError, project_workflow
from .service import NOTICE, TeamError

ROUTINE = "team-learn"
# The two team agents' runs are each bound to what the owner picked (a teammate's item, a project); started any other
# way they would run the model with nothing to work on. The routines board checks this on every start (start_rule).
BOUND_STARTS = {
    ROUTINE: ("team", "The team learning agent starts from a teammate's item on Team, which tells it what to compare."),
    "team-digest": ("projects", "The project agent starts from a project on Projects, which tells it what to read."),
}


def start_rule(routine, action: str, trigger: str, via: str | None) -> StartRefused | None:
    """The board's condition for the team agents (see BOUND_STARTS)."""
    bound = BOUND_STARTS.get(routine.id)
    if bound is None or action != "start" or via == bound[0]:
        return None
    return StartRefused("needs_item", bound[1])


MATCH = 0.3  # token overlap at which a teammate's workflow counts as the same job as one of yours
SKILL_MATCH = 0.5  # share of a skill's name and description words found in one of your workflows


# ---------------------------------------------------------------------------------------------- views
def _mine(rt) -> list[tuple[dict, dict]]:
    """(workflow, its projection for this machine) for each of the owner's reviewed, current workflows."""
    out = []
    for w in rt.catalog.workflows():
        if w.get("archived") or w.get("reviewStatus") != "reviewed":
            continue
        try:
            out.append((w, project_workflow(w, {"blocks": {"timing": True}}).content["workflow"]))
        except ProjectionError:
            continue
    return out


def _match(e: dict, mine: list[tuple[dict, dict]]) -> dict | None:
    """The one of your workflows a teammate's item is the same job as, or None."""
    c = e.get("content") or {}
    best = None
    for w, proj in mine:
        if e.get("kind") == "workflow":
            score = _compare.overlap(proj, c.get("workflow") or {})
            ok = score >= MATCH
        elif e.get("kind") == "skill":
            s = c.get("skill") or {}
            words = _compare.tokens(f"{s.get('name', '').replace('-', ' ')} {s.get('description', '')}")
            bag = _compare.tokens(" ".join([proj.get("title") or "", proj.get("description") or "",
                                            *(st.get("name") or "" for st in proj.get("steps") or [])]))
            score = round(len(words & bag) / len(words), 4) if words else 0.0
            ok = score >= SKILL_MATCH
        else:
            return None
        if ok and (best is None or score > best["overlap"]):
            best = {"workflow_id": w["id"], "title": w.get("title"), "overlap": score}
    return best


def _unreviewed_match(e: dict, rt) -> dict | None:
    """For a teammate's workflow none of your reviewed workflows matches: your current workflow that is the same job but
    not reviewed yet, so the console can say why none is offered (only reviewed workflows are compared or shared).
    Read from your own catalog on this Mac and shown only to you."""
    if e.get("kind") != "workflow":
        return None
    theirs = (e.get("content") or {}).get("workflow") or {}
    best = None
    for w in rt.catalog.workflows():
        if w.get("archived") or w.get("reviewStatus") == "reviewed":
            continue
        mine = {k: w.get(k) for k in ("title", "description", "trigger", "outcome", "apps")}
        mine["steps"] = [{"name": s.get("name")} for s in w.get("stages") or []]
        score = _compare.overlap(mine, theirs)
        if score >= MATCH and (best is None or score > best["overlap"]):
            best = {"workflow_id": w["id"], "title": w.get("title"), "overlap": score, "reviewStatus": w.get("reviewStatus")}
    return best


def library_view(rt, *, kind=None, author=None, q=None, space=None) -> dict:
    team = rt.team
    mine = _mine(rt)
    entries = {e["id"]: e for e in team.library.entries()}
    kept = team.learning.kept()
    items = []
    for s in team.library_items(kind=kind, author=author, q=q, space_id=space, limit=None):
        e = entries.get(s["id"]) or {}
        match = None if s["own"] else _match(e, mine)
        items.append({**s, "verification": (e.get("content") or {}).get("verification"), "match": match,
                      "unreviewed_match": None if s["own"] or match else _unreviewed_match(e, rt), "kept": kept.get(s["id"])})
    return {"items": items, "workflows": [{"id": w["id"], "title": w.get("title")} for w, _ in mine]}


def item_view(rt, item_id: str) -> dict:
    full = rt.team.item(item_id)
    if full is None:
        raise TeamError("No item with that id in your team library.", 404)
    e = rt.team.library.find(full["id"]) or {}
    match = None if full["own"] else _match(e, _mine(rt))
    return {**full, "verification": full["content"].get("verification"), "match": match,
            "unreviewed_match": None if full["own"] or match else _unreviewed_match(e, rt),
            "kept": rt.team.learning.kept().get(full["id"])}


def shared_view(rt, space=None) -> dict:
    team = rt.team
    rosters: dict[str, list] = {}
    out = []
    for s in team.shared(space):
        if s["space"] not in rosters:
            try:
                rosters[s["space"]] = team.roster(s["space"])
            except TeamError:
                rosters[s["space"]] = []
        src = s.get("source") or {}
        w = rt.catalog.get(src["id"]) if src.get("kind") in ("workflow", "skill") and src.get("id") else None
        out.append({**s, "source_title": w.get("title") if w else None, "recipients": rosters[s["space"]]})
    return {"items": out}


def compare_view(rt, workflow_id: str, item_id: str) -> dict:
    team = rt.team
    e = team.library.find(item_id or "")
    if e is None:
        raise TeamError("No item with that id in your team library.", 404)
    out = team.compare({"workflow": workflow_id}, {"item": e["id"]})
    w = rt.catalog.get(out["left_source"]["workflow"]) or {}
    lib = next((s for s in team.library_items(limit=None) if s["id"] == e["id"]), None)
    return {**out, "workflow": {"id": w.get("id"), "title": w.get("title")},
            "item": {**(lib or {}), "verification": e["content"].get("verification")}}


def run_view(rt, workflow_id: str, item_id: str) -> dict | None:
    """The last run for a pair: the store's record, with how the routine's run ended when the record could not say
    (Claude Code missing, a slot taken between the check and the start)."""
    run = rt.team.learning.run(workflow_id, item_id)
    if run is None:
        return None
    last = rt.routines.log.last(ROUTINE)
    mine = last if last and (last.get("started_at") or "") >= (run.get("started_at") or "") else None
    if run.get("state") in ("starting", "running") and ROUTINE not in rt.routines.running() and mine and mine["state"] != "running":
        run.update(state=mine["state"], finished_at=mine.get("finished_at"), error=mine.get("error"))
    run["accepted"] = len(run.get("accepted") or [])
    run["driver"] = mine.get("driver") if mine else None
    run["model"] = mine.get("model") if mine else None
    run["made"] = (_sample(rt) or {}).get("made") if run["driver"] == "replay" else None  # the sandbox's sample run
    return run


# ---------------------------------------------------------------------------------------------- the suggestion agent
def kickoff(workflow_id: str, item_id: str) -> str:
    """The run's first message: ids only (it goes in on standard input; nothing memory-derived is in it)."""
    return (f"The owner compared their workflow {workflow_id} with their teammate's shared item {item_id} and asked what "
            f"they could adopt. Read the workflow with get_workflow (purpose team_learning, workflow_id {workflow_id}) and the "
            f"item with team_item (item_id {item_id}), then submit at most three suggestions with team_suggest.")


class BoundDriver:
    """Wraps the routine's driver so the run's token is bound to the owner's chosen pair from the first call to the
    last, and the pair's record says how the run ended."""

    def __init__(self, inner, learning, workflow_id: str, item_id: str):
        self.inner, self.learning, self.workflow_id, self.item_id = inner, learning, workflow_id, item_id
        self.name = inner.name

    def available(self):
        return self.inner.available()

    def run(self, s) -> Outcome:
        self.learning.bind(s.token, self.workflow_id, self.item_id)
        out = None
        try:
            out = self.inner.run(s)
            return out
        finally:
            ended = "failed" if out is None else "stopped" if s.stop.is_set() and out.ended != "timed_out" else out.ended
            self.learning.unbind(s.token, ended, None if out is None else out.error)


def start_suggestions(rt, workflow_id: str, item_id: str, driver=None) -> dict:
    """The owner's press: start the team learning agent on one of their reviewed workflows and one teammate's item."""
    busy = rt.routines.busy()
    if busy:
        raise ValueError(f"{_holder(rt, busy)} is running; start this when it has finished")
    run = rt.team.learning.begin(workflow_id, item_id)
    wid, iid = run["workflow_id"], run["item_id"]
    inner = driver or rt.routines.driver_factory()
    try:
        view = rt.routines.start(ROUTINE, "manual", kickoff=kickoff(wid, iid), driver=BoundDriver(inner, rt.team.learning, wid, iid),
                                 via="team")
    except ValueError as e:
        rt.team.learning._set_run(wid, iid, state="failed", finished_at=iso(rt.clock()), error=str(e))
        raise
    return {"run": run_view(rt, wid, iid), "routine": view}


def _holder(rt, busy: str) -> str:
    try:
        return rt.routines.get(busy).name
    except KeyError:
        return f"The {busy} routines"


def append_note(rt, workflow_id: str, line: str) -> None:
    """Adopt: one line appended to the owner's notes through the catalog's correction path (answers are kept)."""
    w = rt.catalog.get(workflow_id)
    if w is None:
        raise TeamError("That workflow is no longer in your catalog.", 404)
    text = (w.get("userCorrection") or "").split(ANSWERS_HEADER)[0].strip()
    rt.catalog.correct(workflow_id, f"{text}\n{line}".strip())


def _sample(rt) -> dict | None:
    """Sandbox only: how the suggestion run the demo replays was made, from its fixture (memoryd/samples.py)."""
    from ..samples import for_settings
    from .sandbox import RUN

    return for_settings(rt.settings, RUN)


def team_view(rt, last_scan: dict | None) -> dict:
    from ..console_views import read_receipts

    ident = rt.team.identity()
    try:
        r = rt.routines.get(ROUTINE)
        suggest = {"routine": ROUTINE, "model": rt.routines.model_for(r.switch), "running": ROUTINE in rt.routines.running(),
                   "busy": _holder(rt, rt.routines.busy()) if rt.routines.busy() else None, "sample": _sample(rt)}
    except KeyError:
        suggest = None
    return {"identity": {k: ident[k] for k in ("member_id", "name", "fingerprint", "created")} if ident else None,
            "spaces": rt.team.spaces(), "shared_before": bool(read_receipts(rt, 1, tool="team_share")), "notice": NOTICE,
            "last_scan": last_scan, "suggest": suggest}


# ---------------------------------------------------------------------------------------------- routes
def register_team(mcp, rt, console_token: str) -> None:
    team = rt.team
    state = {"last_scan": None}
    lock = threading.Lock()

    def route(path: str, methods: list[str]):
        def deco(fn):
            @wraps(fn)
            async def handler(request: Request):
                tok = bearer(request.headers)
                if not (tok and hmac.compare_digest(tok, console_token)):
                    return JSONResponse({"error": "unauthorized"}, status_code=401)
                body = {}
                if request.method == "POST":
                    raw = await request.body()
                    try:
                        body = json.loads(raw) if raw else {}
                    except json.JSONDecodeError:
                        return JSONResponse({"error": "body is not JSON"}, status_code=400)
                    if not isinstance(body, dict):
                        return JSONResponse({"error": "body is a JSON object"}, status_code=400)
                try:
                    result = await anyio.to_thread.run_sync(lambda: fn(request, body))
                except (PolicyLocked, StartRefused) as e:
                    return typed_refusal(e)
                except TeamError as e:
                    return JSONResponse({"error": str(e)}, status_code=e.status)
                except CatalogError as e:
                    return JSONResponse({"error": str(e)}, status_code=e.status)
                except KeyError as e:
                    return JSONResponse({"error": f"not found: {e.args[0]}"}, status_code=404)
                except ValueError as e:
                    return JSONResponse({"error": str(e)}, status_code=400)
                return JSONResponse(result)

            mcp.custom_route(path, methods=methods)(handler)
            return fn

        return deco

    def q(request, name):
        return request.query_params.get(name) or None

    def text(body, name) -> str:
        v = body.get(name)
        if not isinstance(v, str) or not v.strip():
            raise ValueError(f"{name} is required")
        return v.strip()

    # ---------------------------------------------------------------- you and your spaces
    @route("/v1/team", ["GET"])
    def team_get(request, body):
        return team_view(rt, state["last_scan"])

    @route("/v1/team/identity", ["POST"])
    def identity_create(request, body):
        out = team.create_identity(text(body, "name"))
        return {k: out[k] for k in ("member_id", "name", "fingerprint", "created")}

    @route("/v1/team/spaces", ["POST"])
    def space_create(request, body):
        return team.create_space(text(body, "path"), text(body, "name"))

    @route("/v1/team/spaces/join", ["POST"])
    def space_join(request, body):
        return team.join_space(text(body, "path"))

    # ---------------------------------------------------------------- members
    @route("/v1/team/members", ["GET"])
    def members(request, body):
        return team.members(q(request, "space"))

    @route("/v1/team/members/{mid}/pin", ["POST"])
    def pin(request, body):
        return team.pin(body.get("space"), request.path_params["mid"])

    @route("/v1/team/members/{mid}/unpin", ["POST"])
    def unpin(request, body):
        return team.unpin(body.get("space"), request.path_params["mid"])

    # ---------------------------------------------------------------- sharing
    def source(body) -> dict:
        src = body.get("source")
        if not isinstance(src, dict):
            raise ValueError("source is {kind, id} (a workflow or a skill) or a note")
        opts = body.get("options")
        if opts is not None and not isinstance(opts, dict):
            raise ValueError("options is {blocks, edits, project}")
        return src

    @route("/v1/team/preview", ["POST"])
    def preview(request, body):
        """Exactly what Share would seal. A read: nothing is written."""
        return team.preview(body.get("space"), source(body), body.get("options"))

    @route("/v1/team/share", ["POST"])
    def share(request, body):
        return team.share(body.get("space"), source(body), body.get("options"), confirm=text(body, "confirm"))

    @route("/v1/team/shared", ["GET"])
    def shared(request, body):
        return shared_view(rt, q(request, "space"))

    @route("/v1/team/shared/{iid}/withdraw", ["POST"])
    def withdraw(request, body):
        return team.withdraw(request.path_params["iid"])

    # ---------------------------------------------------------------- reading
    @route("/v1/team/scan", ["GET", "POST"])
    def scan(request, body):
        if request.method == "GET":
            return {"scan": state["last_scan"]}
        out = {"at": iso(rt.clock()), **team.scan(body.get("space"))}
        with lock:
            state["last_scan"] = out
        return out

    @route("/v1/team/library", ["GET"])
    def library(request, body):
        return library_view(rt, kind=q(request, "kind"), author=q(request, "author"), q=q(request, "q"), space=q(request, "space"))

    @route("/v1/team/library/{iid}", ["GET"])
    def library_item(request, body):
        return item_view(rt, request.path_params["iid"])

    @route("/v1/team/library/{iid}/keep", ["POST"])
    def keep(request, body):
        if not isinstance(body.get("keep"), bool):
            raise ValueError("keep must be true or false")
        return team.learning.keep(request.path_params["iid"], body["keep"])

    @route("/v1/team/workflows/{wid}/matches", ["GET"])
    def matches(request, body):
        wid = request.path_params["wid"]
        w = rt.catalog.get(wid)
        if w is None:
            raise TeamError("Workflow not found.", 404)
        return {"workflow": {"id": w["id"], "title": w.get("title")}, "items": team.related(wid, limit=20)}

    @route("/v1/team/compare", ["GET"])
    def compare(request, body):
        wid, iid = q(request, "workflow"), q(request, "item")
        if not wid or not iid:
            raise ValueError("workflow and item are required")
        return compare_view(rt, wid, iid)

    # ---------------------------------------------------------------- suggestions
    @route("/v1/team/suggest", ["POST"])
    def suggest(request, body):
        return start_suggestions(rt, text(body, "workflow_id"), text(body, "item_id"))

    @route("/v1/team/suggestions", ["GET"])
    def suggestions(request, body):
        wid, iid = q(request, "workflow"), q(request, "item")
        try:
            model = rt.routines.model_for(rt.routines.get(ROUTINE).switch)
        except KeyError:
            model = None
        return {"suggestions": team.learning.suggestions(wid, iid), "run": run_view(rt, wid, iid) if wid and iid else None,
                "running": ROUTINE in rt.routines.running(), "model": model, "routine": ROUTINE, "sample": _sample(rt)}

    @route("/v1/team/suggestions/{sid}/adopt", ["POST"])
    def adopt(request, body):
        return team.learning.adopt(request.path_params["sid"], lambda wid, line: append_note(rt, wid, line))

    @route("/v1/team/suggestions/{sid}/dismiss", ["POST"])
    def dismiss(request, body):
        return team.learning.dismiss(request.path_params["sid"])

    # ---------------------------------------------------------------- projects (the Projects screen: projects_api.py)
    from .projects_api import register_projects

    register_projects(route, rt)

    # ---------------------------------------------------------------- sandbox only (memoryd dev)
    if getattr(rt.settings, "demo", False):
        from . import sandbox

        @route("/v1/demo/team/suggest", ["POST"])
        def demo_suggest(request, body):
            """Replay the sample suggestion run (written by hand) for the refund comparison: the same tools, checks and
            receipts, no model."""
            return sandbox.run_recorded(rt, body.get("workflow_id"), body.get("item_id"))

        @route("/v1/demo/team/publish", ["POST"])
        def demo_publish(request, body):
            return sandbox.publish_next(rt)

        @route("/v1/demo/team/withdraw", ["POST"])
        def demo_withdraw(request, body):
            return sandbox.withdraw_one(rt, body.get("item_id"))
