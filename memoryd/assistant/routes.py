"""The assistant's Control API, under /v1/assistant (docs/control-api.md, "The owner's assistant"). Console token only.

Registered from control.py in one line, as the event stream is. Errors are {"error": "...", "code": "..."}: 409 when the
assistant cannot take the request now (off, paused, busy, already answering) with a `code` the panel words itself
around, 404 for an unknown id, 400 for a bad body. In the sandbox only, POST /v1/demo/assistant/ask starts the sample
turn (assistant/sample.py).
"""

from __future__ import annotations

import hmac
import json

import anyio
from starlette.requests import Request
from starlette.responses import JSONResponse

from ..control import bearer, typed_refusal
from ..policy import PolicyLocked
from ..routines.board import StartRefused
from ..workflows.catalog import CatalogError
from .service import Assistant, Refused

PREFIX = "/v1/assistant"


def register_assistant(mcp, rt, console_token: str) -> None:
    a: Assistant = rt.assistant

    def route(path: str, methods: list[str]):
        def deco(fn):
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
                        return JSONResponse({"error": "body must be a JSON object"}, status_code=400)
                try:
                    result = await anyio.to_thread.run_sync(lambda: fn(request, body))
                except (PolicyLocked, StartRefused) as e:
                    return typed_refusal(e)
                except Refused as e:
                    return JSONResponse({"error": str(e), "code": e.code}, status_code=e.status)
                except KeyError as e:
                    return JSONResponse({"error": f"not found: {e.args[0]}"}, status_code=404)
                except CatalogError as e:
                    return JSONResponse({"error": str(e)}, status_code=e.status)
                except ValueError as e:
                    return JSONResponse({"error": str(e)}, status_code=400)
                return JSONResponse(result)

            mcp.custom_route(PREFIX + path, methods=methods)(handler)
            return fn

        return deco

    @route("", ["GET"])
    def status(request, body):
        """Whether the assistant can answer now (and why not), its model, the running turn, and the disclosure."""
        return a.status()

    @route("/settings", ["POST"])
    def settings(request, body):
        on, model, disclosure = body.get("on"), body.get("model"), body.get("disclosure")
        if on is not None and not isinstance(on, bool):
            raise ValueError("on must be true or false")
        if model is not None and not isinstance(model, str):
            raise ValueError("model must be a string")
        return a.configure(on=on, model=model, disclosure=disclosure if isinstance(disclosure, int) else None)

    @route("/chats", ["GET", "DELETE"])
    def chats(request, body):
        if request.method == "DELETE":
            return a.delete_all()
        return {"chats": a.chats()}

    @route("/chats/{cid}", ["GET", "DELETE"])
    def chat(request, body):
        cid = request.path_params["cid"]
        return a.delete(cid) if request.method == "DELETE" else a.chat(cid)

    @route("/ask", ["POST"])
    def ask(request, body):
        """Start a turn: {question, page, chat_id?} or, for a new feedback conversation, {feedback_workflow_id, page}."""
        q, cid, wid = body.get("question"), body.get("chat_id"), body.get("feedback_workflow_id")
        for k, v in (("question", q), ("chat_id", cid), ("feedback_workflow_id", wid)):
            if v is not None and not isinstance(v, str):
                raise ValueError(f"{k} must be a string")
        return a.ask(q, body.get("page"), chat_id=cid, feedback_workflow=wid)

    @route("/stop", ["POST"])
    def stop(request, body):
        return {"stopping": a.stop()}

    @route("/turns/{tid}/receipts", ["GET"])
    def turn_receipts(request, body):
        """What one answer read: its receipts in full (references and sizes, never text)."""
        return a.turn_receipts(request.path_params["tid"])

    @route("/proposals/{pid}/apply", ["POST"])
    def apply(request, body):
        return a.apply(request.path_params["pid"])

    @route("/proposals/{pid}/dismiss", ["POST"])
    def dismiss(request, body):
        return a.dismiss(request.path_params["pid"])

    if getattr(rt.settings, "demo", False):  # sandbox only: memoryd dev never uses the real data folder
        from .sample import ask_sample

        async def demo_ask(request: Request):
            """The sample turn (assistant/sample.py): a scripted run through the routines board, real reads through the
            gate, a hand-written answer, nothing sent to a model. Body: {page?}."""
            tok = bearer(request.headers)
            if not (tok and hmac.compare_digest(tok, console_token)):
                return JSONResponse({"error": "unauthorized"}, status_code=401)
            raw = await request.body()
            try:
                body = json.loads(raw) if raw else {}
            except json.JSONDecodeError:
                return JSONResponse({"error": "body is not JSON"}, status_code=400)
            if not isinstance(body, dict):
                return JSONResponse({"error": "body must be a JSON object"}, status_code=400)
            try:
                return JSONResponse(await anyio.to_thread.run_sync(lambda: ask_sample(rt, body.get("page"))))
            except Refused as e:
                return JSONResponse({"error": str(e), "code": e.code}, status_code=e.status)
            except ValueError as e:
                return JSONResponse({"error": str(e)}, status_code=400)

        mcp.custom_route("/v1/demo/assistant/ask", methods=["POST"])(demo_ask)
