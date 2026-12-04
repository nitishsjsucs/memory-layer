"""Control API routes of the Skills screen (docs/control-api.md, "Skills"). Console token only, like every /v1 route.

  GET  /v1/skills                 every skill: learned drafts, drafts made from workflows, installed skills, the learner
  POST /v1/skills/{id}/edit       the owner's words replace the learner's (it can no longer change that draft)
  POST /v1/skills/{id}/install    into the folders GET /v1/workflows/skill-targets lists (the owner confirmed them)
  POST /v1/skills/{id}/dismiss    the draft goes, and its name is never saved again
  POST /v1/skills/learner         the learner's schedule (its switch, start and stop are the /v1/routines routes)
  POST /v1/demo/skills/replay     sandbox only: the sample learner run on the sample week (written by hand), no model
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
from .replay import recorded
from .service import ROUTINE


def register_skills(mcp, rt, console_token: str) -> None:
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
                except KeyError as e:
                    return JSONResponse({"error": f"not found: {e.args[0]}"}, status_code=404)
                except ValueError as e:
                    return JSONResponse({"error": str(e)}, status_code=400)
                return JSONResponse(result)

            mcp.custom_route(path, methods=methods)(handler)
            return fn

        return deco

    skills = rt.skills

    @route("/v1/skills", ["GET"])
    def overview(request, body):
        return skills.overview()

    @route("/v1/skills/{sid}/edit", ["POST"])
    def edit(request, body):
        return skills.edit(request.path_params["sid"], body)

    @route("/v1/skills/{sid}/install", ["POST"])
    def install(request, body):
        return skills.install(request.path_params["sid"])

    @route("/v1/skills/{sid}/dismiss", ["POST"])
    def dismiss(request, body):
        return skills.dismiss(request.path_params["sid"])

    @route("/v1/skills/learner", ["POST"])
    def learner(request, body):
        schedule = body.get("schedule")
        if not isinstance(schedule, str) or not schedule.strip():
            raise ValueError('schedule must be one such as "every 6h", "daily" or "manual"')
        board = rt.routines
        board.configure(board.get(ROUTINE).switch, schedule=schedule.strip())  # validated there
        return skills.learner_view()

    if getattr(rt.settings, "demo", False):  # sandbox only: memoryd dev never uses the real data folder
        @route("/v1/demo/skills/replay", ["POST"])
        def demo_replay(request, body):
            """The sample learner run on the sample week (written by hand), through the learner's own token, tools and
            checks."""
            pace = body.get("pace", 0.35)
            if not isinstance(pace, (int, float)) or isinstance(pace, bool) or not 0 <= pace <= 5:
                raise ValueError("pace must be a number of seconds from 0 to 5")
            holder = rt.routines.busy()
            if holder is not None:
                raise ValueError(f"the {holder} routine is running; replay when it has finished")
            skills.store.clear()  # the sample run starts from no learned drafts
            return rt.routines.start(ROUTINE, "demo", driver=recorded(rt.gate, pace_s=float(pace)))
