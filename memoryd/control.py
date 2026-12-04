"""Control API v1 for the console (see docs/control-api.md). Every route needs the per-start console token."""

from __future__ import annotations

import hmac
import json
from datetime import date, timedelta
from functools import wraps

import anyio
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from . import console_views as views
from .capture import parse_ts
from .consent import DURATIONS, ConsentError
from .connect import connect_snippets
from .db import iso
from .frames import FRAME_HEADERS, NO_STORE, THUMBNAIL_WIDTH, FrameError, Frames
from .own_agents import PREFIXES as OWN_PREFIXES, is_reserved, kind as client_kind
from .policy import PolicyLocked, describe_access, scope_lines
from .routines.board import StartRefused
from .workflows import release as wfrel
from .workflows.activity import sessions as day_sessions
from .workflows.catalog import CatalogError, owner_view
from .workflows.drafting import markdown, skill_targets


LOCKED = 423  # HTTP 423 Locked: the policy file is invalid, so this route cannot answer honestly


def typed_refusal(e: Exception) -> JSONResponse | None:
    """The answer for a refusal that carries its reason, on every Control API route: the locked state (423, code
    policy_invalid, and the policy state /v1/status shows) and a start or switch-on the routines board refused
    (StartRefused: its own status and code). None for any other error."""
    if isinstance(e, PolicyLocked):
        return JSONResponse({"error": str(e), "code": "policy_invalid", "policy": e.state}, status_code=LOCKED)
    if isinstance(e, StartRefused):
        return JSONResponse({"error": str(e), "code": e.code}, status_code=e.status)
    return None


def bearer(headers) -> str | None:
    if not headers:
        return None
    value = headers.get("authorization") or headers.get("Authorization") or ""
    return value[7:].strip() if value.lower().startswith("bearer ") else None


def _ts(value: str | None):
    return parse_ts(value) if value else None


def register_control(mcp, rt, console_token: str) -> None:
    gate, s = rt.gate, rt.settings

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
                try:
                    result = await anyio.to_thread.run_sync(lambda: fn(request, body))
                except (PolicyLocked, StartRefused) as e:
                    return typed_refusal(e)
                except KeyError as e:
                    return JSONResponse({"error": f"not found: {e.args[0]}"}, status_code=404)
                except CatalogError as e:
                    return JSONResponse({"error": str(e)}, status_code=e.status)
                except (ValueError, ConsentError) as e:
                    return JSONResponse({"error": str(e)}, status_code=400)
                return JSONResponse(result)

            mcp.custom_route(path, methods=methods)(handler)
            return fn

        return deco

    def agent_names() -> dict:
        return {cid: c.get("display_name", cid) for cid, c in rt.clients.list().items()}

    def consent_view(c: dict) -> dict:
        pol = rt.shown_policy()  # the purpose's words only; a consent's scope is its own snapshot
        g = rt.ledger.consent.grant_of(c)
        return {**{k: v for k, v in c.items() if k != "grant"}, "agent_name": agent_names().get(c["client_id"], c["client_id"]),
                "purpose_description": pol.purposes.get(c["purpose"], "") if pol else "", "scope": scope_lines(g), "grant": c["grant"]}

    # ---------------------------------------------------------------- status and pause
    @route("/v1/status", ["GET"])
    def status(request, body):
        now = rt.clock()
        agents = [cid for cid, c in rt.clients.list().items() if c.get("status") == "active" and client_kind(cid) == "agent"]
        cat = rt.catalog.read()  # parsed once per change of the file, so polling stays cheap
        current = [w for w in cat["workflows"] if not w.get("archived")]
        return {
            **rt.ledger.pause.status(now),
            "retrieval": s.retrieval,
            "demo": bool(getattr(s, "demo", False)),
            "search": gate.retriever.mode if hasattr(gate.retriever, "mode") else s.retrieval,
            "policy": rt.policy_state(),  # valid, path, version, sha256, error, since: answers whatever the file holds
            "index": {k: v for k, v in rt.index.stats().items() if k != "cursors"},
            "capture": {"ok": rt.capture_error is None and rt.capture_control_error is None, "url": s.capture_url,
                        "error": rt.capture_error or rt.capture_control_error, "recording": rt.recording},
            "consent_pending": len(rt.ledger.consent.list("pending", now)),
            "agents": len(agents),
            "receipts": rt.ledger.receipts.count(),
            "workflows": {"revision": cat["revision"], "count": len(current),
                          "unreviewed": sum(1 for w in current if (w.get("reviewStatus") or "unreviewed") == "unreviewed"),
                          "running": bool(rt.agents is not None and rt.agents.running())},
            "resources": rt.sampler.latest(),
        }

    @route("/v1/pause", ["POST"])
    def pause(request, body):
        minutes = body.get("minutes")
        if minutes is not None and (not isinstance(minutes, int) or not 1 <= minutes <= 7 * 24 * 60):
            raise ValueError("minutes must be a whole number from 1 to 10080, or null")
        out = rt.ledger.pause.pause(rt.clock(), minutes)
        return {**out, "capture": rt.reconcile_capture()}

    @route("/v1/resume", ["POST"])
    def resume(request, body):
        out = rt.ledger.pause.resume()
        return {**out, "capture": rt.reconcile_capture()}

    def forget_range(args) -> tuple:
        now = rt.clock()
        if args.get("last_minutes") is not None:
            minutes = args["last_minutes"]
            if isinstance(minutes, str) and minutes.isdigit():
                minutes = int(minutes)
            if not isinstance(minutes, int) or not 1 <= minutes <= 7 * 24 * 60:
                raise ValueError("last_minutes must be a whole number from 1 to 10080")
            return now - timedelta(minutes=minutes), now
        if args.get("from") and args.get("to"):
            start, end = parse_ts(args["from"]), parse_ts(args["to"])
            if start is None or end is None:
                raise ValueError("from and to must be ISO 8601 times")
            return start, end
        raise ValueError("give last_minutes, or from and to")

    @route("/v1/forget", ["POST"])
    def forget(request, body):
        return rt.forget(*forget_range(body))

    @route("/v1/forget/preview", ["GET"])
    def forget_preview(request, body):
        """What Forget of this range would remove. Reads only: nothing is deleted, no receipt is written."""
        return views.forget_preview(rt, *forget_range(dict(request.query_params)))

    @route("/v1/home", ["GET"])
    def home(request, body):
        """The Home screen in one read: what waits for the owner, what each outside agent asked for today, and how the
        workflow agents are doing. Capture and memory status come from /v1/status."""
        return views.home(rt)

    if getattr(s, "demo", False):  # sandbox only: memoryd dev sets MEMORYLAYER_DEMO=1 and never uses the real data folder
        @route("/v1/demo/agent", ["POST"])
        def demo_agent(request, body):
            if not body.get("agent") or not body.get("tool"):
                raise ValueError("agent and tool are required")
            return rt.demo_agent(body["agent"], body["tool"], body.get("args") or {})

        @route("/v1/demo/reset", ["POST"])
        def demo_reset(request, body):
            return rt.demo_reset()

        @route("/v1/demo/tamper", ["POST"])
        def demo_tamper(request, body):
            return rt.demo_tamper()

        @route("/v1/demo/workflows/verify-tampered", ["POST"])
        def demo_workflows_verify_tampered(request, body):
            """Change one quote in a copy of a saved workflow and run the publish check on it. Nothing is saved."""
            return rt.demo_verify_tampered()

        @route("/v1/demo/workflows/record", ["POST"])
        def demo_workflows_record(request, body):
            """Run the real agents on the sample week from an empty catalog and record the run for replay."""
            return rt.demo_record_workflows(body.get("model") or "opus")

        @route("/v1/demo/workflows/replay", ["POST"])
        def demo_workflows_replay(request, body):
            """Run the workflow agents on the sample week from the recorded run: same gate, checks and catalog, live."""
            return rt.demo_replay_workflows(float(body.get("pace", 0.35)))

    @route("/v1/ingest", ["POST"])
    def ingest(request, body):
        if s.retrieval != "index":
            raise ValueError("ingest runs only in index mode")
        return rt.ingest_now()

    # ---------------------------------------------------------------- agents
    @route("/v1/agents", ["GET"])
    def agents(request, body):
        now = rt.clock()
        pol = rt.shown_policy()  # while the file is invalid, the grants it last held (none is in force: see /v1/status)
        out = []
        for cid, c in sorted(rt.clients.list().items()):
            last = rt.ledger.receipts.last_for(cid)
            out.append({
                "id": cid, "name": c.get("display_name", cid), "status": c.get("status"), "kind": client_kind(cid),
                "created_at": iso(parse_ts(c["created_at"])) if c.get("created_at") else None,
                "grants": sorted(pol.grants.get(cid, {})) if pol else [],
                "temporary": [{"consent_id": x["id"], "purpose": x["purpose"], "expires_at": x["expires_at"], "uses_left": x["uses_left"]}
                              for x in rt.ledger.consent.active_for(cid, now)],
                "last_request": {k: last.get(k) for k in ("seq", "ts", "decision", "purpose", "tool")} if last else None,
            })
        # own_prefixes: the ids memoryd reserves for Memory Layer's own agents (own_agents.py), for the console to name
        return {"agents": out, "own_prefixes": list(OWN_PREFIXES)}

    @route("/v1/agents", ["POST"])
    def add_agent(request, body):
        cid = (body.get("id") or "").strip()
        name = (body.get("name") or "").strip() or None
        if is_reserved(cid):  # Memory Layer's own agents and the owner (own_agents.py); minting would take over the token
            raise ValueError(f"{cid!r} is reserved for Memory Layer itself; choose another id")
        token = rt.clients.mint(cid, name)  # raises ValueError for a bad id
        return {"id": cid, "name": name or cid, "token": token, "snippets": connect_snippets(token, s.host, s.port)}

    @route("/v1/agents/{cid}", ["DELETE"])
    def revoke_agent(request, body):
        cid = request.path_params["cid"]
        if not rt.clients.revoke(cid):
            raise KeyError(cid)
        return {"revoked": True}

    # ---------------------------------------------------------------- policy
    @route("/v1/policy", ["GET"])
    def policy(request, body):
        """The policy in force. While the file is invalid: `valid` false with the error, and the content of the last valid
        file for reference (empty when memoryd started locked); none of it is in force then."""
        st = rt.policy_state()
        pol = rt.shown_policy()
        head = {k: st[k] for k in ("valid", "error", "since", "path", "version", "sha256")}
        if pol is None:
            return {**head, "purposes": [], "grants": {}, "ingest": {"redact": [], "exclude": {"apps": [], "window_globs": [], "url_domains": []}}}
        return {
            **head,
            "purposes": [{"id": p, "description": d, "requestable": pol.requestable(p),
                          "consent_scope": scope_lines(pol.consent_grants[p]) if pol.requestable(p) else None}
                         for p, d in pol.purposes.items()],
            "grants": {cid: [{**describe_access(g, pol.purposes.get(p, "")), "scope": scope_lines(g)} for p, g in sorted(gs.items())]
                       for cid, gs in sorted(pol.grants.items())},
            "ingest": {"redact": list(pol.ingest.redact), "exclude": pol.ingest.exclude.to_dict()},
        }

    # ---------------------------------------------------------------- receipts
    @route("/v1/receipts", ["GET"])
    def receipts(request, body):
        qp = request.query_params
        limit = max(1, min(1000, int(qp.get("limit", "100"))))
        return {"receipts": views.read_receipts(rt, limit, client_id=qp.get("agent") or None, decision=qp.get("decision") or None,
                                                who=qp.get("who") or None, workflow=qp.get("workflow") or None,
                                                consent=qp.get("consent") or None, tool=qp.get("tool") or None)}

    @route("/v1/receipts/verify", ["GET"])
    def verify(request, body):
        v = rt.ledger.receipts.verify()
        return {"ok": v.ok, "count": v.count, "first_bad_seq": v.first_bad_seq, "detail": v.detail, "head": v.head}

    @route("/v1/receipts/{seq:int}", ["GET"])
    def receipt_one(request, body):
        r = rt.ledger.receipts.get(request.path_params["seq"])
        if r is None:
            raise KeyError(request.path_params["seq"])
        return r

    # ---------------------------------------------------------------- consent
    @route("/v1/consent", ["GET"])
    def consent_list(request, body):
        status = request.query_params.get("status", "pending")
        return {"consent": [consent_view(c) for c in rt.ledger.consent.list(status, rt.clock())]}

    @route("/v1/consent/{cid}/approve", ["POST"])
    def consent_approve(request, body):
        duration = body.get("duration", "1h")
        if duration not in DURATIONS:
            raise ValueError(f"duration must be one of {', '.join(DURATIONS)}")
        return consent_view(rt.ledger.consent.approve(request.path_params["cid"], duration, rt.clock()))

    @route("/v1/consent/{cid}/deny", ["POST"])
    def consent_deny(request, body):
        return consent_view(rt.ledger.consent.deny(request.path_params["cid"], rt.clock()))

    @route("/v1/consent/{cid}/revoke", ["POST"])
    def consent_revoke(request, body):
        return consent_view(rt.ledger.consent.revoke(request.path_params["cid"], rt.clock()))

    @route("/v1/consent/{cid}/preview", ["GET"])
    def consent_preview(request, body):
        return gate.lens("", "", q=request.query_params.get("q"), consent_id=request.path_params["cid"])

    # ---------------------------------------------------------------- the owner's search and the lens
    @route("/v1/moments", ["GET"])
    def moments(request, body):
        """Where references (from receipts or workflows) are in memory now: {ref: {id, ref, ts}}; gone refs are left out."""
        refs = [r.strip() for r in (request.query_params.get("refs") or "").split(",") if r.strip()]
        return {"moments": views.resolve_refs(rt, refs)}

    @route("/v1/search", ["GET"])
    def search(request, body):
        qp = request.query_params
        limit = max(1, min(2000, int(qp.get("limit", "50"))))
        total, rows = rt.index.owner_search(qp.get("q") or None, source=qp.get("source") or None, app=qp.get("app") or None,
                                            start=_ts(qp.get("from")), end=_ts(qp.get("to")), limit=limit, offset=int(qp.get("offset", "0")))
        return {"total": total, "results": [{
            "id": r.id, "ref": r.moment.ref, "ts": iso(r.moment.ts), "source": r.moment.source, "app": r.moment.app,
            "window": r.moment.window, "url": r.moment.url, "domain": r.domain, "speaker": r.moment.speaker,
            "text_source": r.moment.text_source, "text": r.moment.text} for r in rows]}

    # ---------------------------------------------------------------- workflows: the catalog, the agents, drafts
    cat = rt.catalog

    def summary(w: dict) -> dict:
        stages = w.get("stages") or []
        t = w.get("timing") or {}
        return {"id": w["id"], "title": w.get("title"), "description": w.get("description"), "trigger": w.get("trigger"),
                "outcome": w.get("outcome"), "frequency": w.get("frequency"), "repetitions": w.get("repetitions"), "apps": w.get("apps"),
                "people": w.get("people"), "quality": w.get("quality"), "evidenceStatus": w.get("evidenceStatus"),
                "stageCount": len(stages), "stagesWithProcedure": sum(1 for st in stages if st.get("procedure")),
                "averageMinutes": t.get("averageMinutes"), "timedRuns": t.get("sampleCount") or 0,
                "openQuestions": len(w.get("openQuestions") or []) + sum(len(st.get("openQuestions") or []) for st in stages),
                "reviewStatus": w.get("reviewStatus") or "unreviewed", "archived": bool(w.get("archived")),
                "needsWorkflowReview": bool(w.get("needsWorkflowReview")), "userEdited": bool(w.get("userEdits")),
                "lastReviewedAt": w.get("lastReviewedAt"), "createdAt": w.get("createdAt"), "revision": w.get("revision"),
                "lastChangedBy": w.get("lastChangedBy"), "reviewReset": w.get("reviewReset"),
                "evidenceDeleted": w.get("evidenceDeleted"), "evidenceExpired": w.get("evidenceExpired"),
                "textRemoved": w.get("textRemoved"), "userEditedAt": w.get("userEditedAt"), "sharing": views.sharing(w),
                "variables": len(w.get("variables") or []), "variableSuggestions": len(w.get("variableSuggestions") or [])}

    def found(wid: str) -> dict:
        w = cat.get(wid)
        if w is None:
            raise KeyError(wid)
        return w

    @route("/v1/workflows", ["GET"])
    def workflows(request, body):
        """The owner's catalog: every workflow the agents published, with the owner's review state."""
        qp = request.query_params
        data = cat.read()
        wfs = [w for w in data["workflows"] if (qp.get("archived") == "1") == bool(w.get("archived"))]
        if qp.get("q"):
            wfs = [w for w in wfs if wfrel.matches(w, qp["q"])]
        return {"revision": data["revision"], "checkedThrough": data.get("checkedThrough"), "analyzedAt": data.get("analyzedAt"),
                "archivedCount": sum(1 for w in data["workflows"] if w.get("archived")), "workflows": [summary(w) for w in wfs]}

    @route("/v1/workflows/agents", ["GET"])
    def workflow_agents(request, body):
        """The workflow agents' status; in the sandbox, `sample` says how the run Replay plays was made (samples.py)."""
        from .samples import for_settings

        return {**rt.agents.status(), "sample": for_settings(s, rt.WORKFLOW_RECORDING)}

    @route("/v1/workflows/agents/run", ["POST"])
    def workflow_agents_run(request, body):
        return rt.agents.run_now(body.get("trigger") or "manual")

    @route("/v1/workflows/agents/stop", ["POST"])
    def workflow_agents_stop(request, body):
        return rt.agents.stop()

    @route("/v1/workflows/agents/settings", ["POST"])
    def workflow_agents_settings(request, body):
        return rt.agents.set_settings(**{k: body[k] for k in ("enabled", "model", "schedule_hours") if k in body})

    # ---------------------------------------------------------------- routines: Memory Layer's own agents
    @route("/v1/routines", ["GET"])
    def routines(request, body):
        """Every routine with its declaration, switch, schedule, state and last runs with cost: one call for the screen."""
        return rt.routines.status()

    @route("/v1/routines/{rid}", ["GET"])
    def routine_one(request, body):
        """One routine in full: its prompt and its last runs with their activity labels."""
        return rt.routines.view(rt.routines.get(request.path_params["rid"]), full=True)

    @route("/v1/routines/{rid}/start", ["POST"])
    def routine_start(request, body):
        return rt.routines.start(request.path_params["rid"], "manual")

    @route("/v1/routines/{rid}/stop", ["POST"])
    def routine_stop(request, body):
        return rt.routines.stop(request.path_params["rid"])

    @route("/v1/routines/{rid}/switch", ["POST"])
    def routine_switch(request, body):
        """The owner's on/off choice (a grouped routine switches its group). Off stops it and revokes its token."""
        r = rt.routines.get(request.path_params["rid"])
        if not isinstance(body.get("on"), bool):
            raise ValueError("on must be true or false")
        rt.routines.configure(r.switch, on=body["on"])
        return rt.routines.view(r)

    @route("/v1/workflows/profile", ["GET", "POST"])
    def workflow_profile(request, body):
        return cat.set_profile(body.get("about", "")) if request.method == "POST" else cat.profile()

    @route("/v1/workflows/stars", ["GET", "POST"])
    def workflow_stars(request, body):
        if request.method == "POST":
            if body.get("delete"):
                if not cat.unstar(body["delete"]):
                    raise KeyError(body["delete"])
                return {"deleted": body["delete"]}
            start, end = _ts(body.get("start")), _ts(body.get("end"))
            if not start or not end:
                raise ValueError("start and end are required")
            return cat.star(start, end, body.get("note"))
        return {"stars": cat.stars()}

    @route("/v1/workflows/day", ["GET"])
    def workflow_day(request, body):
        """One day as work sessions, each labelled with the catalog workflow it belongs to (the owner sees everything)."""
        d = date.fromisoformat(request.query_params.get("day") or gate.clock().astimezone().date().isoformat())
        tz = gate.clock().astimezone().tzinfo
        from datetime import datetime as _dt, timezone as _tz
        start = _dt.combine(d, _dt.min.time(), tzinfo=tz).astimezone(_tz.utc)
        moments = rt.index.moments_in(None, start, start + timedelta(days=1))
        wfs = [w for w in cat.workflows() if not w.get("archived")]
        refs = set().union(*(wfrel.cited_refs(w) for w in wfs)) if wfs else set()
        visible = rt.index.moments_by_refs(refs)
        out = []
        for sess in day_sessions(moments, limit=500):
            w = wfrel.label_session(wfs, sess["start"], sess["end"], visible)
            m = sess.pop("first")
            out.append({**sess, "workflow": w["title"] if w else None, "workflow_id": w["id"] if w else None,
                        "first": {"ref": m.ref, "ts": iso(m.ts), "app": m.app, "window": m.window, "text": m.text[:300]}})
        local = lambda ts: _ts(ts).astimezone(tz).date()  # noqa: E731
        stars = [st for st in cat.stars() if local(st["start"]) <= d <= local(st["end"])]
        return {"date": d.isoformat(), "moments": len(moments), "sessions": out, "stars": stars}

    def skill_home():
        from pathlib import Path as _Path

        return rt.settings.home / "agent-home" if rt.settings.demo else _Path.home()

    @route("/v1/workflows/skill-targets", ["GET"])
    def workflow_skill_targets(request, body):
        """The folders install-skill writes to on this machine, shown before the owner confirms."""
        return {"targets": [str(p) for p in skill_targets(skill_home())]}

    @route("/v1/workflows/{wid}", ["GET"])
    def workflow_get(request, body):
        """The owner's view: evidence rendered from memory as it is now; nothing the index no longer holds."""
        wid = request.path_params["wid"]
        stored = found(wid)
        live = cat.live(stored)
        return {"workflow": owner_view(stored, live), "versions": [{k: v.get(k) for k in ("revision", "savedAt", "by")} for v in cat.versions(wid)],
                "skill": rt.drafts.skill(wid), "guide": rt.drafts.guide(wid),
                "sharing": views.sharing(stored, live if live is not None else {})}

    @route("/v1/workflows/{wid}/edit", ["POST"])
    def workflow_edit(request, body):
        return {"workflow": cat.owner_record(cat.edit(request.path_params["wid"], body))}

    @route("/v1/workflows/{wid}/variables", ["POST"])
    def workflow_variables(request, body):
        """The owner's inputs and outputs: one operation per call (create, update, add_example, remove_example, apply,
        delete, accept, dismiss). Agents never reach this route."""
        return {"workflow": cat.owner_record(cat.variable(request.path_params["wid"], body))}

    @route("/v1/workflows/{wid}/correct", ["POST"])
    def workflow_correct(request, body):
        return {"workflow": cat.owner_record(cat.correct(request.path_params["wid"], body.get("correction"), body.get("answers")))}

    @route("/v1/workflows/{wid}/markdown", ["GET"])
    def workflow_markdown(request, body):
        return {"markdown": markdown(cat.owner_record(found(request.path_params["wid"])))}

    @route("/v1/workflows/{wid}/draft", ["POST"])
    def workflow_draft(request, body):
        kind = body.get("kind")
        if kind not in ("skill", "sop"):
            raise ValueError("kind must be skill or sop")
        return rt.drafts.generate(kind, cat.owner_record(found(request.path_params["wid"])), rt.agents.settings()["model"])

    @route("/v1/workflows/{wid}/install-skill", ["POST"])
    def workflow_install_skill(request, body):
        return rt.drafts.install_skill(request.path_params["wid"], skill_home())

    @route("/v1/lens", ["POST"])
    def lens(request, body):
        if not body.get("agent") or not body.get("purpose"):
            raise ValueError("agent and purpose are required")
        return gate.lens(body["agent"], body["purpose"], q=body.get("q"), time_range=body.get("time_range"),
                         view_from=_ts(body.get("from")), view_to=_ts(body.get("to")))

    # ---------------------------------------------------------------- frames: pixels, for the owner only (memoryd/frames.py)
    # The owner's own pixels: while the policy file is invalid, checked against the last valid file's exclusions and
    # retention (what is stored was stored under them); with none, refused as locked.
    frames = Frames(rt.index, rt.capture, lambda: rt.shown_policy() or rt.policy(), lambda: rt.clock(),
                    sample_frames=bool(getattr(s, "demo", False)))

    async def frame(request: Request):
        """The screenshot behind a moment, by its reference: the image, or with /thumbnail a smaller one (`width`
        64-1920, default 384). Console token only; not an MCP tool, and never part of any JSON response."""
        tok = bearer(request.headers)
        if not (tok and hmac.compare_digest(tok, console_token)):
            return JSONResponse({"error": "unauthorized"}, status_code=401, headers=NO_STORE)
        width = None
        if request.url.path.endswith("/thumbnail"):
            raw = request.query_params.get("width") or str(THUMBNAIL_WIDTH)
            width = int(raw) if raw.isdigit() else 0
        try:
            f = await anyio.to_thread.run_sync(lambda: frames.get(request.path_params["ref"], width=width))
        except FrameError as e:
            return JSONResponse(e.body(), status_code=e.status, headers=NO_STORE)
        except PolicyLocked as e:
            return typed_refusal(e)
        return Response(f.data, media_type=f.content_type, headers=FRAME_HEADERS)

    mcp.custom_route("/v1/frames/{ref}", methods=["GET"])(frame)
    mcp.custom_route("/v1/frames/{ref}/thumbnail", methods=["GET"])(frame)

    from .event_stream import register_events  # GET /v1/events: the console's live updates (server-sent events)

    register_events(mcp, rt, console_token)

    from .voice import register_voice  # voice answers: /v1/voice, /v1/voice/transcribe, /v1/workflows/{id}/voice/fill

    register_voice(mcp, rt, console_token)

    from .skills.routes import register_skills  # skill learning: /v1/skills (the Skills screen), /v1/demo/skills/replay

    register_skills(mcp, rt, console_token)

    from .automate.routes import register_automations  # Automate my work: /v1/automations (and its sandbox triggers)

    register_automations(mcp, rt, console_token)

    from .assistant.routes import register_assistant  # /v1/assistant: the owner's assistant panel (memoryd/assistant/)

    register_assistant(mcp, rt, console_token)

    from .team.api import register_team  # /v1/team/…: the Team screen and its suggestion agent (memoryd/team/api.py)

    register_team(mcp, rt, console_token)
