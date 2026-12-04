"""The Control API for Automate my work (see docs/control-api.md, "Automations"). Console token only, like every route.

Nothing here lets an agent create an automation: the finder's token is not the console token, and an automation is
created only by POST /v1/automations/proposals/{id}/approve.
"""

from __future__ import annotations

import hmac
import json
from functools import wraps

import anyio
from starlette.requests import Request
from starlette.responses import JSONResponse

from ..control import bearer, typed_refusal
from ..policy import PolicyLocked
from ..routines.board import StartRefused
from .proposal import ProposalError


def register_automations(mcp, rt, console_token: str) -> None:
    svc = rt.automations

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
                        return JSONResponse({"error": "body must be a JSON object"}, status_code=400)
                try:
                    result = await anyio.to_thread.run_sync(lambda: fn(request, body))
                except (PolicyLocked, StartRefused) as e:  # AccessEnded among them: a conflict with the owner's choice
                    return typed_refusal(e)
                except KeyError as e:
                    return JSONResponse({"error": f"not found: {e.args[0]}"}, status_code=404)
                except (ValueError, ProposalError) as e:
                    return JSONResponse({"error": str(e)}, status_code=400)
                return JSONResponse(result)

            mcp.custom_route(path, methods=methods)(handler)
            return fn

        return deco

    def pid(request) -> str:
        return request.path_params["pid"]

    def aid(request) -> str:
        return request.path_params["aid"]

    @route("/v1/automations", ["GET"])
    def automations(request, body):
        """The Automations screen in one read: the finder, proposals waiting, and every automation with its last result.
        In the sandbox, `samples` says how the replayable finder and test runs were made."""
        from .replay import samples

        return {**svc.status(), "samples": samples(rt)}

    @route("/v1/automations/find", ["POST"])
    def find(request, body):
        """Start the finder now ("Find something to automate", or "Automate this" with a workflow_id)."""
        wid = body.get("workflow_id")
        if wid is not None and not isinstance(wid, str):
            raise ValueError("workflow_id must be a string")
        return svc.find(wid, body.get("model"))

    @route("/v1/automations/workflows/{wid}", ["GET"])
    def workflow_check(request, body):
        """Whether "Automate this" can start for this workflow, with memoryd's count of days and occasions."""
        return svc.workflow_check(request.path_params["wid"])

    @route("/v1/automations/proposals/{pid}", ["GET"])
    def proposal(request, body):
        return svc.proposal_view(svc.proposal(pid(request)))

    @route("/v1/automations/proposals/{pid}/preview", ["POST"])
    def preview(request, body):
        """Exactly what approving with these edits would write, and the scope it would get. Nothing is written."""
        return svc.preview(pid(request), body)

    @route("/v1/automations/proposals/{pid}/approve", ["POST"])
    def approve(request, body):
        return svc.approve(pid(request), body)

    @route("/v1/automations/proposals/{pid}/dismiss", ["POST"])
    def dismiss(request, body):
        return svc.dismiss(pid(request))

    @route("/v1/automations/{aid}", ["GET", "DELETE"])
    def one(request, body):
        if request.method == "DELETE":
            return svc.delete(aid(request))
        return svc.view(aid(request), full=True)

    @route("/v1/automations/{aid}/edit", ["POST"])
    def edit(request, body):
        return svc.edit(aid(request), body)

    @route("/v1/automations/{aid}/switch", ["POST"])
    def switch(request, body):
        return svc.switch(aid(request), body.get("on"))

    @route("/v1/automations/{aid}/run", ["POST"])
    def run(request, body):
        """Test run: once, now."""
        return svc.test_run(aid(request))

    if getattr(rt.settings, "demo", False):  # sandbox only (memoryd dev): the sample runs, no model
        from .replay import demo_propose, demo_test_run

        @route("/v1/demo/automations/propose", ["POST"])
        def demo_find(request, body):
            """Replay the sample finder run on the sample week: same tool, same checks, a real proposal."""
            return demo_propose(rt, float(body.get("pace", 0.3)))

        @route("/v1/demo/automations/{aid}/run", ["POST"])
        def demo_run(request, body):
            """Replay the sample test run of the sample automation through this automation's own token and tools."""
            return demo_test_run(rt, aid(request), float(body.get("pace", 0.3)))
