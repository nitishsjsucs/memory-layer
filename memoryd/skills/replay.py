"""A scripted skill-learner run: the same tool calls a model would make, issued through memoryd's tools with the run's
own token, so the gate, the learner's grant, memoryd's checks and the receipts are exactly those of a real run.

The sandbox's guided demo replays fixtures/skill_run/sample_week.json with it (a sample run written by hand, not
recorded from a model: its `made` field says so), and tests script runs with it. Times in a
script may be written `@<day>T<hh:mm:ss>`: a local time on a day relative to today (`@-4T15:13:00`), the way
fixtures/work_week.json places its moments, so a script made on one day replays on any other.
"""

from __future__ import annotations

import json
import re
from datetime import timedelta
from pathlib import Path

from ..db import iso
from ..routines import Outcome, Session

RECORDING = Path(__file__).resolve().parent.parent.parent / "fixtures" / "skill_run" / "sample_week.json"
_AT = re.compile(r"^@(-?\d+)T(\d\d):(\d\d):(\d\d)$")


def translate(value, clock):
    """Every `@<day>T<hh:mm:ss>` in a script, as the ISO time it names today."""
    if isinstance(value, dict):
        return {k: translate(v, clock) for k, v in value.items()}
    if isinstance(value, list):
        return [translate(v, clock) for v in value]
    if isinstance(value, str):
        m = _AT.match(value)
        if m:
            day, hh, mm, ss = (int(x) for x in m.groups())
            local = (clock().astimezone() + timedelta(days=day)).replace(hour=hh, minute=mm, second=ss, microsecond=0)
            return iso(local)
    return value


def call(gate, token: str, tool: str, args: dict):
    """One call as the learner's MCP server would run it: a tool it does not list, or arguments the server would
    reject, come back as an error like a refused call (and the unlisted one leaves its deny receipt)."""
    from ..tools import dispatch

    try:
        return dispatch(gate, token, tool, dict(args or {}), listed=True)
    except KeyError:
        return {"ok": False, "error": f"unknown tool {tool}"}
    except ValueError as e:
        return {"ok": False, "error": str(e)}


def refused(out) -> str | None:
    if isinstance(out, dict) and (out.get("ok") is False or out.get("decision") in ("deny", "error")):
        return str(out.get("error") or out.get("message") or out.get("reason") or "refused")
    return None


class Script:
    """A driver that issues a fixed list of calls ({tool, args}) and ends with `final`. `results` keeps every answer,
    for tests. `pace_s` spaces the calls so the console can follow the run in the guided demo."""

    name = "replay"

    def __init__(self, gate, calls: list[dict], final: str | None = None, pace_s: float = 0.0):
        self.gate, self.calls, self.final, self.pace_s = gate, calls, final, pace_s
        self.results: list = []

    def available(self) -> str | None:
        return None

    def run(self, s: Session) -> Outcome:
        for c in self.calls:
            if s.stop.is_set():
                return Outcome("stopped")
            args = translate(c.get("args") or {}, self.gate.clock)
            s.on_call(c["tool"], args)
            out = call(self.gate, s.token, c["tool"], args)
            self.results.append(out)
            err = refused(out)
            s.on_result(c["tool"], err is None, err, {})
            if self.pace_s:
                s.stop.wait(self.pace_s)
        return Outcome("finished", self.final)


def load_recording(path: Path = RECORDING) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def recorded(gate, path: Path = RECORDING, pace_s: float = 0.0) -> Script:
    rec = load_recording(path)
    return Script(gate, rec["calls"], rec.get("final"), pace_s)
