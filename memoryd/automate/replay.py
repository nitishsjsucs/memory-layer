"""The sandbox's sample runs for Automate my work: the finder's run on the sample week, and the test run of the
automation it proposes. Both were written by hand, not recorded from a model (each fixture's `made` field says how it
was made, and the console's label follows it: memoryd/samples.py). Each is replayed as a routines driver (no model, no
process): its tool calls go through the run's own token, the gate and memoryd's checks exactly as a model's would, and
the run's closing text stands in for the model's last message.

The runs are written for the sample week (fixtures/work_week.json, the invented company Orbit). `{workflow}` in a
run's argument is the reviewed refund workflow's id in this catalog (ids are minted when a workflow is published).
"""

from __future__ import annotations

import json
import time
from pathlib import Path

from ..routines import Outcome

FIXTURES = Path(__file__).resolve().parent.parent.parent / "fixtures" / "automate"
FINDER_RUN = FIXTURES / "finder_run.json"
TEST_RUN = FIXTURES / "test_run.json"


def samples(rt) -> dict | None:
    """Sandbox only: how the finder run and the test run were made, from their fixtures (memoryd/samples.py)."""
    from ..samples import for_settings

    if not getattr(rt.settings, "demo", False):
        return None
    return {"finder": for_settings(rt.settings, FINDER_RUN), "test": for_settings(rt.settings, TEST_RUN)}


def _fill(v, values: dict):
    if isinstance(v, dict):
        return {k: _fill(x, values) for k, x in v.items()}
    if isinstance(v, list):
        return [_fill(x, values) for x in v]
    if isinstance(v, str) and v.startswith("{") and v.endswith("}") and v[1:-1] in values:
        return values[v[1:-1]]
    return v


class Recorded:
    """A routines driver that plays a sample run. A call to a tool the routine was not given is skipped (the owner may
    have narrowed the list); a refused call ends the run as failed, so a replayed result never stands on a read that
    did not happen."""

    name = "replay"

    def __init__(self, recording: dict, gate, values: dict, pace_s: float = 0.0):
        self.rec, self.gate, self.values, self.pace_s = recording, gate, values, pace_s

    def available(self) -> str | None:
        return None

    def run(self, s) -> Outcome:
        from ..tools import dispatch

        made = 0
        for step in self.rec["calls"]:
            if s.stop.is_set():
                return Outcome("stopped")
            tool, args = step["tool"], _fill(step.get("args") or {}, self.values)
            if tool not in s.routine.tools:
                continue
            s.on_call(tool, args)
            try:
                out = dispatch(self.gate, s.token, tool, args, listed=True)
            except (KeyError, ValueError) as e:
                out = {"ok": False, "error": str(e)}
            ok = isinstance(out, dict) and not (out.get("ok") is False or out.get("decision") in ("deny", "error", "consent_pending"))
            err = None if ok else str(out.get("error") or out.get("message") or out.get("reason") or "refused")[:400]
            s.on_result(tool, ok, err, {})
            if not ok:
                return Outcome("failed", error=f"The sample run's {tool} call was refused: {err}")
            made += 1
            if self.pace_s:
                time.sleep(self.pace_s)
        if not made:
            return Outcome("failed", error="None of the sample run's calls uses a tool this routine has.")
        return Outcome("finished", self.rec["text"])


def _load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def refund_workflow(rt) -> dict:
    wfs = [w for w in rt.catalog.workflows() if not w.get("archived") and "refund" in (w.get("title") or "").lower()]
    w = next((w for w in wfs if w.get("reviewStatus") == "reviewed"), None)
    if w is None:
        raise ValueError("The sample proposal is for the refund workflow: replay the workflow agents on Workflows, then mark "
                         "the refund workflow reviewed.")
    return w


def demo_propose(rt, pace: float = 0.3) -> dict:
    """Sandbox only: the finder's sample run, through the board like a real start (one slot, logged, receipted)."""
    w = refund_workflow(rt)
    driver = Recorded(_load(FINDER_RUN), rt.gate, {"workflow": w["id"]}, pace)
    return rt.routines.start("automate", "demo", driver=driver)


def demo_test_run(rt, aid: str, pace: float = 0.3) -> dict:
    """Sandbox only: the sample test run, through this automation's own token and tools."""
    m = rt.automations.meta(aid)
    driver = Recorded(_load(TEST_RUN), rt.gate, {"workflow": m["workflow_id"]}, pace)
    return rt.automations.test_run(aid, driver=driver)
