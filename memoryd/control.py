"""Control API v1 for the console (see docs/control-api.md). Every route needs the per-start console token."""

from __future__ import annotations

import hmac
import json
from functools import wraps

import anyio
from starlette.requests import Request
from starlette.responses import JSONResponse

from .capture import parse_ts
from .consent import DURATIONS, ConsentError
from .connect import connect_snippets
from .db import iso
from .policy import describe_access, scope_lines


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
                except KeyError as e:
                    return JSONResponse({"error": f"not found: {e.args[0]}"}, status_code=404)
                except (ValueError, ConsentError) as e:
                    return JSONResponse({"error": str(e)}, status_code=400)
                return JSONResponse(result)

            mcp.custom_route(path, methods=methods)(handler)
            return fn

        return deco

    def agent_names() -> dict:
        return {cid: c.get("display_name", cid) for cid, c in rt.clients.list().items()}

    def consent_view(c: dict) -> dict:
        pol = rt.policy()
        g = rt.ledger.consent.grant_of(c)
        return {**{k: v for k, v in c.items() if k != "grant"}, "agent_name": agent_names().get(c["client_id"], c["client_id"]),
                "purpose_description": pol.purposes.get(c["purpose"], ""), "scope": scope_lines(g), "grant": c["grant"]}

    # ---------------------------------------------------------------- status and pause
    @route("/v1/status", ["GET"])
    def status(request, body):
        now = rt.clock()
        pol = rt.policy()
        agents = [c for c in rt.clients.list().values() if c.get("status") == "active"]
        return {
            **rt.ledger.pause.status(now),
            "retrieval": s.retrieval,
            "search": gate.retriever.mode if hasattr(gate.retriever, "mode") else s.retrieval,
            "policy": {"version": pol.version, "sha256": pol.sha256[:12]},
            "index": {k: v for k, v in rt.index.stats().items() if k != "cursors"},
            "capture": {"ok": rt.capture_error is None and rt.capture_control_error is None, "url": s.capture_url,
                        "error": rt.capture_error or rt.capture_control_error, "recording": rt.recording},
            "consent_pending": len(rt.ledger.consent.list("pending", now)),
            "agents": len(agents),
            "receipts": rt.ledger.receipts.count(),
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

    @route("/v1/forget", ["POST"])
    def forget(request, body):
        from datetime import timedelta

        now = rt.clock()
        if body.get("last_minutes") is not None:
            minutes = body["last_minutes"]
            if not isinstance(minutes, int) or not 1 <= minutes <= 7 * 24 * 60:
                raise ValueError("last_minutes must be a whole number from 1 to 10080")
            start, end = now - timedelta(minutes=minutes), now
        elif body.get("from") and body.get("to"):
            start, end = parse_ts(body["from"]), parse_ts(body["to"])
        else:
            raise ValueError("give last_minutes, or from and to")
        return rt.forget(start, end)

    @route("/v1/ingest", ["POST"])
    def ingest(request, body):
        if s.retrieval != "index":
            raise ValueError("ingest runs only in index mode")
        return rt.ingest_now()

    # ---------------------------------------------------------------- agents
    @route("/v1/agents", ["GET"])
    def agents(request, body):
        now = rt.clock()
        pol = rt.policy()
        out = []
        for cid, c in sorted(rt.clients.list().items()):
            last = rt.ledger.receipts.last_for(cid)
            out.append({
                "id": cid, "name": c.get("display_name", cid), "status": c.get("status"),
                "created_at": iso(parse_ts(c["created_at"])) if c.get("created_at") else None,
                "grants": sorted(pol.grants.get(cid, {})),
                "temporary": [{"consent_id": x["id"], "purpose": x["purpose"], "expires_at": x["expires_at"], "uses_left": x["uses_left"]}
                              for x in rt.ledger.consent.active_for(cid, now)],
                "last_request": {k: last.get(k) for k in ("seq", "ts", "decision", "purpose", "tool")} if last else None,
            })
        return {"agents": out}

    @route("/v1/agents", ["POST"])
    def add_agent(request, body):
        cid = (body.get("id") or "").strip()
        name = (body.get("name") or "").strip() or None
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
        pol = rt.policy()
        return {
            "version": pol.version, "sha256": pol.sha256[:12], "path": pol.path,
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
        return {"receipts": rt.ledger.receipts.read(limit, client_id=qp.get("agent") or None, decision=qp.get("decision") or None, newest_first=True)}

    @route("/v1/receipts/verify", ["GET"])
    def verify(request, body):
        v = rt.ledger.receipts.verify()
        return {"ok": v.ok, "count": v.count, "first_bad_seq": v.first_bad_seq, "detail": v.detail, "head": v.head}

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

    @route("/v1/lens", ["POST"])
    def lens(request, body):
        if not body.get("agent") or not body.get("purpose"):
            raise ValueError("agent and purpose are required")
        return gate.lens(body["agent"], body["purpose"], q=body.get("q"), time_range=body.get("time_range"),
                         view_from=_ts(body.get("from")), view_to=_ts(body.get("to")))
