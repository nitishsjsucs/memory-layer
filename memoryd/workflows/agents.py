"""Run the four workflow agents: one discovery cycle at a time, each role when the workspace says it has work.

Each agent is a routine (memoryd/routines/builtin/workflow-<role>/routine.md): Claude Code in headless mode with no
built-in tools and exactly one MCP server, memoryd, as its own registered client (workflow_discover, workflow_deepen,
workflow_review, workflow_maintain), allowed exactly the four tools its prompt names. So every read goes through the gate
(scope, masking, budget, receipt) and every write through the workspace and evidence checks. It runs with the user's own
Claude Code login; the console says plainly that what the scope releases goes to Claude. The prompts are still
prompts/shared.md plus one file per role, assembled by the routine's declaration in the same way as before.

This module decides which role runs next; the routines runner launches, stops, times and logs each run, and the
routines board schedules the cycle (the group `workflows`) and holds the one model-using slot while it runs.

The cycle loop mirrors event chaining: after each run, the next role that is ready runs (discover, maintain, deepen,
review), until review closes the cycle, nothing is ready, or the run budget is spent. A run that saves nothing
(its workspace receipt did not move) ends the cycle as incomplete: "missing output".

Recording and replay. A live run can be recorded: every tool call each role made, in order, with the moments' refs.
Replaying a recording re-issues those calls through the same gate and catalog code, so verification, receipts and
the catalog are produced live; only the model's decisions come from the recording. The sample week ships with one.
"""

from __future__ import annotations

import copy
import json
import re
import threading
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

from ..db import iso
from ..files import read_json, write_json
from ..routines.declaration import MODELS, schedule_seconds
from ..routines.runner import RETURNED_IDS, SERVER, Outcome, Session, returned_ids  # noqa: F401 - re-exported
from . import workspace as wsm

PROMPTS = Path(__file__).parent / "prompts"
ORDER = (wsm.DISCOVER, wsm.MAINTAIN, wsm.DEEPEN, wsm.REVIEW)
LABELS = {wsm.DISCOVER: "Discovering workflows", wsm.DEEPEN: "Investigating workflow evidence",
          wsm.REVIEW: "Reviewing workflow drafts", wsm.MAINTAIN: "Checking feedback and existing workflows"}
NAMES = {t: f"Workflow agent: {t.capitalize()}" for t in wsm.TASKS}
GROUP = "workflows"  # the routines group the four agents belong to: one switch, one schedule, one model
MAX_RUNS = 16
_ISO = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$")
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def client_id(task: str) -> str:
    return f"workflow_{task}"


def routine_id(task: str) -> str:
    return f"workflow-{task}"


def task_of(routine) -> str:
    """The role a workflow routine plays (drivers that script or replay a role need it)."""
    return routine.client_id.removeprefix("workflow_")


def system_prompt(task: str) -> str:
    """The prompt as it was always assembled; the routine's declaration produces exactly this (tests compare them)."""
    return (PROMPTS / "shared.md").read_text(encoding="utf-8") + "\n\n" + (PROMPTS / f"{task}.md").read_text(encoding="utf-8")


def kickoff(task: str, now: datetime) -> str:
    first = ("Start or resume the cycle with workflow_workspace start, then read context." if task == wsm.DISCOVER
             else "Read workflow_workspace context first.")
    return (f"You are the {task} agent. The time now is {iso(now)} (the user's time zone is UTC{now.astimezone().strftime('%z')}). "
            f"{first} Do your role completely, then end with one factual sentence about what you saved.")


def describe_call(tool: str, args: dict) -> str:
    """A short label for the console's activity list, declared with the tool. It names at most a search query or a
    draft title, in curly quotes; Forget scrubs both (scrub_label)."""
    from ..tools import describe_call as label

    return label(tool, args)


def scrub_label(label: str) -> str:
    """The content-free form of an activity label, as the tool declared it: no search query, no draft title."""
    from ..tools import scrub_label as scrub

    return scrub(label)


RUN_FIELDS = (("id", None), ("trigger", None), ("state", "queued"), ("started_at", None), ("finished_at", None),
              ("current", None), ("activity", list), ("runs", list), ("changes", None), ("error", None),
              ("error_code", None), ("driver", "claude-code"), ("model", None))
# state: queued | processing | complete | incomplete | failed; current: {task, label, since};
# activity: [{at, task, label, status, detail?}]; runs: [{task, started, finished, status, calls}]


class RunState:
    """The cycle's record, a view of the dict the routines log keeps (so Forget, which scrubs the log in place, scrubs
    what the console is shown too)."""

    def __init__(self, data: dict):
        object.__setattr__(self, "_d", data)

    @classmethod
    def new(cls, **values) -> "RunState":
        d = {k: (v() if callable(v) else v) for k, v in RUN_FIELDS}
        d.update(values)
        return cls(d)

    def __getattr__(self, k):
        try:
            return self._d[k]
        except KeyError:
            raise AttributeError(k) from None

    def __setattr__(self, k, v):
        self._d[k] = v

    def to_dict(self) -> dict:
        return copy.deepcopy(self._d)


class Stopped(Exception):
    pass


# ---------------------------------------------------------------------------------------------- drivers
class ReplayDriver:
    """Re-issues a recorded run's tool calls through the gate in-process, translated to the moments' current times."""

    name = "replay"

    def __init__(self, recording: dict, gate, index, pace_s: float = 0.0):
        self.rec, self.gate, self.pace_s = recording, gate, pace_s
        self.cursor = 0
        self.id_map: dict[str, str] = {}  # recorded draft/workflow id -> the id the server minted on replay
        old = recording.get("refs") or {}
        now_map = {ref: iso(m.ts) for ref, m in index.moments_by_refs(set(old.values())).items()}
        self.ts_map = {ts: now_map[ref] for ts, ref in old.items() if ref in now_map}
        rec_day = datetime.fromisoformat(recording["recorded_at"].replace("Z", "+00:00")).astimezone().date()
        self.day_shift = timedelta(days=(gate.clock().astimezone().date() - rec_day).days)

    def available(self) -> str | None:
        return None if self.cursor < len(self.rec["runs"]) else "The recording has no more runs."

    def translate(self, v):
        if isinstance(v, dict):
            return {k: self.translate(x) for k, x in v.items()}
        if isinstance(v, list):
            return [self.translate(x) for x in v]
        if isinstance(v, str):
            if v in self.id_map:
                return self.id_map[v]
            if v in self.ts_map:
                return self.ts_map[v]
            if _ISO.match(v):
                t = datetime.fromisoformat(v.replace("Z", "+00:00")) + self.day_shift
                return iso(t)
            if _DATE.match(v):
                return (datetime.strptime(v, "%Y-%m-%d") + self.day_shift).strftime("%Y-%m-%d")
        return v

    def run(self, s: Session) -> Outcome:
        task = task_of(s.routine)
        if self.cursor >= len(self.rec["runs"]):
            return Outcome("failed", error="recording exhausted")
        run = self.rec["runs"][self.cursor]
        self.cursor += 1
        if run["task"] != task:
            return Outcome("failed", error=f"replay diverged: expected {run['task']}, the workspace wanted {task}")
        for call in run["calls"]:
            if s.stop.is_set():
                return Outcome("stopped")
            args = self.translate(call["args"])
            s.on_call(call["tool"], args)
            out = call_tool(self.gate, s.token, call["tool"], args)
            ok = not (isinstance(out, dict) and (out.get("ok") is False or out.get("decision") in ("deny", "error")))
            ids = returned_ids(out) if ok else {}
            for k, old in (call.get("returned") or {}).items():
                if ids.get(k):
                    self.id_map[old] = ids[k]
            s.on_result(call["tool"], ok, (out or {}).get("error") if isinstance(out, dict) else None, ids)
            if call.get("ok") is not None and call["ok"] != ok:
                return Outcome("failed", error=f"replay diverged at {call['tool']}: {(out or {}).get('error')}")
            if self.pace_s:
                s.stop.wait(self.pace_s)
        return Outcome("finished", run.get("final"))


def call_tool(gate, token: str, tool: str, a: dict):
    """One tool call through the gate in-process, as the agent's MCP server would run it (replay and tests).
    A tool its server does not list, or arguments it would reject, come back as an error like a refused call."""
    from ..tools import REGISTRY, dispatch

    a = dict(a or {})
    if tool in REGISTRY.tools and any(x.name == "purpose" for x in REGISTRY.get(tool).args):
        a.setdefault("purpose", "workflow_mapping")
    try:
        return dispatch(gate, token, tool, a, listed=True)
    except KeyError:
        return {"ok": False, "error": f"unknown tool {tool}"}
    except ValueError as e:
        return {"ok": False, "error": str(e)}


# ---------------------------------------------------------------------------------------------- the cycle
class WorkflowAgents:
    """The workflow discovery cycle: which role runs next, from the shared workspace. Runs go through the routines
    board (rt.routines), which launches, stops, times and logs them; the cycle's own record lives in the routines log."""

    def __init__(self, rt, settings_dir: Path, mcp_url: str | None = None, notify: Callable[[str], None] | None = None):
        self.rt, self.dir, self.mcp_url, self.notify = rt, Path(settings_dir), mcp_url, notify
        self.dir.mkdir(parents=True, exist_ok=True)
        self.board = rt.routines
        self.settings_path = self.dir / "settings.json"
        self.lock = threading.Lock()
        self.stop_event = threading.Event()
        self.thread: threading.Thread | None = None
        self.driver = None
        self.model: str | None = None
        self.recording: dict | None = None
        self._migrate_settings()
        self.board.add_group(GROUP, self)

    # -------------------------------------------------------------- the record
    @property
    def state(self) -> RunState | None:
        d = self.board.log.cycle(GROUP)
        return RunState(d) if isinstance(d, dict) else None

    @state.setter
    def state(self, value: RunState | None) -> None:
        self.board.log.set_cycle(GROUP, None if value is None else value._d)

    def _save_state(self) -> None:
        self.board.log.save()

    def clear(self) -> None:
        """The sandbox's reset: stop, and drop the cycle's record and the four agents' runs."""
        if self.running():
            self.stop()
        self.board.log.clear([routine_id(t) for t in wsm.TASKS], cycle=GROUP)

    # -------------------------------------------------------------- settings
    def _migrate_settings(self) -> None:
        """Whether the agents run by themselves, their model and their schedule are the routines board's now (one
        switch for the group); an older settings.json hands them over once and keeps only what is the cycle's own."""
        local = read_json(self.settings_path, {})
        if not isinstance(local, dict) or not {"enabled", "model", "schedule_hours"} & local.keys():
            return
        hours = local.get("schedule_hours")
        self.board.configure(GROUP, on=bool(local["enabled"]) if local.get("enabled") is not None else None,
                             model=local.get("model") if local.get("model") in MODELS else None,
                             schedule=f"every {int(hours)}h" if isinstance(hours, int) and 1 <= hours <= 168 else None, seed=True)
        write_json(self.settings_path, {k: v for k, v in local.items() if k not in ("enabled", "model", "schedule_hours")})

    def settings(self) -> dict:
        local = read_json(self.settings_path, {})
        every = schedule_seconds(self.board.schedule_for(GROUP)) or 86400
        return {"enabled": self.board.is_on(GROUP), "model": self.board.model_for(GROUP), "schedule_hours": max(1, every // 3600),
                "notified_at": local.get("notified_at") if isinstance(local, dict) else None}

    def set_settings(self, **changes) -> dict:
        if "model" in changes and changes["model"] not in MODELS:
            raise ValueError(f"model must be one of {sorted(MODELS)}")
        if "schedule_hours" in changes and not 1 <= int(changes["schedule_hours"]) <= 168:
            raise ValueError("schedule_hours must be 1..168")
        hours = changes.get("schedule_hours")
        enabled = changes.get("enabled")
        # turning discovery off stops a running cycle and revokes the agents' access (the board's switch)
        self.board.configure(GROUP, on=None if enabled is None else bool(enabled), model=changes.get("model"),
                             schedule=None if hours is None else f"every {int(hours)}h")
        if changes.get("notified_at") is not None:
            local = read_json(self.settings_path, {})
            write_json(self.settings_path, {**(local if isinstance(local, dict) else {}), "notified_at": changes["notified_at"]})
        return self.settings()

    def running(self) -> bool:
        return self.thread is not None and self.thread.is_alive()

    def status(self) -> dict:
        cat = self.rt.catalog.read()
        ws = cat["agentWorkspace"]
        now = self.rt.clock()
        drafts = sorted((ws.get("drafts") or {}).values(), key=lambda d: d.get("version", 0))
        st = self.state
        with self.board.log.lock:
            run = st.to_dict() if st else None
        return {
            "settings": self.settings(), "models": MODELS, "running": self.running(),
            "run": run,
            "checkedThrough": cat.get("checkedThrough"), "catalogRevision": cat["revision"],
            "cycle": ws.get("cycle"), "ready": {t: wsm.ready(ws, t, now) for t in wsm.TASKS}, "canFinish": wsm.can_finish(ws),
            "drafts": [{"id": d["id"], "status": d["status"], "assignee": d.get("assignee"),
                        "title": (d.get("payload") or {}).get("title"), "history": d.get("history") or [],
                        "decision": d.get("decision"), "rejections": d.get("rejections") or [],
                        "workflowId": (d.get("receipt") or {}).get("workflowId")} for d in drafts],
            "researchNotes": ws.get("researchNotes") or {}, "receipts": ws.get("receipts") or {},
        }

    # -------------------------------------------------------------- running a cycle
    def run_now(self, trigger: str = "manual", driver=None, record: Path | None = None) -> dict:
        """Start a cycle (the owner's button, the schedule, the sandbox's replay or recording). It holds the routines'
        one model-using slot until it ends; while another routine holds it, this is refused (ValueError)."""
        with self.lock:
            if self.running():
                return self.state.to_dict()
            self.board.claim(GROUP, trigger)  # the board's one check: not while paused or locked
            try:
                s = self.settings()
                self.stop_event.clear()
                self.driver = driver or self.board.driver_factory()
                self.model = None if self.driver.name == "replay" else s["model"]
                self.state = RunState.new(id=str(uuid.uuid4()), trigger=trigger, driver=self.driver.name, model=self.model)
                self.recording = {"recorded_at": iso(self.rt.clock()), "model": s["model"], "runs": []} if record else None
                self.thread = threading.Thread(target=self._cycle, args=(record,), name="workflow-agents", daemon=True)
                self.thread.start()
            except BaseException:
                self.board.release(GROUP)
                raise
            return self.state.to_dict()

    def wait(self, timeout: float | None = None) -> dict:
        if self.thread:
            self.thread.join(timeout)
        st = self.state
        return st.to_dict() if st else {}

    def stop(self) -> dict:
        """Stop the cycle: the running agent's process group is ended (runner), the workspace cycle is paused so it
        can be resumed. Returns when the cycle's thread has finished (or after 10 s)."""
        self.stop_event.set()
        self.rt.catalog.pause()
        if self.thread and self.thread is not threading.current_thread():
            self.thread.join(10)
        st = self.state
        return st.to_dict() if st else {}

    def forget(self) -> bool:
        """Owner forget: every routine's log (the cycle's too) keeps its shape, but search queries, draft titles and
        closing notes go."""
        return self.board.log.forget() > 0

    def _event(self, task: str, label: str, status: str = "running", detail: str | None = None) -> None:
        st = self.state
        item = {"at": iso(self.rt.clock()), "task": task, "label": label, "status": status}
        if detail:
            item["detail"] = detail
        with self.board.log.lock:
            st.activity.append(item)
            del st.activity[:-200]
            self._save_state()

    def _cycle(self, record: Path | None) -> None:
        st = self.state
        with self.board.log.lock:
            st.state, st.started_at = "processing", iso(self.rt.clock())
            self._save_state()
        self.board.publish(GROUP, "processing")
        cat = self.rt.catalog
        try:
            problem = self.driver.available()
            if problem:
                raise RuntimeError(problem)
            for _ in range(MAX_RUNS):
                if self.stop_event.is_set():
                    raise Stopped()
                ws = cat.workspace()
                now = self.rt.clock()
                if (ws.get("cycle") or {}).get("status") == "complete" and st.runs:
                    break
                task = next((t for t in ORDER if wsm.ready(ws, t, now)), None)
                if task is None:
                    break
                before = ((ws.get("receipts") or {}).get(task) or {}).get("revision", 0)
                run = {"task": task, "started": iso(now), "calls": 0, "status": "running"}
                with self.board.log.lock:
                    st.runs.append(run)
                    st.current = {"task": task, "label": LABELS[task], "since": iso(now)}
                self._event(task, LABELS[task], "running")
                calls: list = []

                def on_call(tool, args, task=task, calls=calls, run=run):
                    with self.board.log.lock:
                        run["calls"] += 1
                        calls.append({"tool": tool, "args": args})
                        st.current = {"task": task, "label": describe_call(tool, args), "since": iso(self.rt.clock())}
                    self._event(task, describe_call(tool, args), "running")

                def on_result(tool, ok, err, ids=None, task=task, calls=calls):
                    for c in reversed(calls):
                        if c["tool"] == tool and "ok" not in c:
                            c["ok"] = ok
                            if ids:
                                c["returned"] = ids
                            break
                    if not ok:
                        self._event(task, f"{describe_call(tool, calls[-1]['args'] if calls else {})} was refused", "error", err)

                res = self.board.execute(self.board.get(routine_id(task)), kickoff(task, now), trigger=st.trigger, model=self.model,
                                         driver=self.driver, on_call=on_call, on_result=on_result, stop=self.stop_event, cycle=st.id)
                if res.ended == "stopped":
                    raise Stopped()
                with self.board.log.lock:
                    run["finished"] = iso(self.rt.clock())
                if self.recording is not None:
                    self.recording["runs"].append({"task": task, "calls": calls, "final": res.text})
                after = ((cat.workspace().get("receipts") or {}).get(task) or {}).get("revision", 0)
                if res.ended == "timed_out":
                    run["status"] = "timeout"
                    raise _Incomplete("timeout", f"The {task} agent ran out of time.")
                if res.ended != "finished":
                    run["status"] = "failed"
                    raise _Incomplete("agent_failed", f"The {task} agent stopped: {(res.error or '').strip()[:300]}")
                if after == before:
                    run["status"] = "missing_output"
                    raise _Incomplete("missing_output", f"The {task} agent finished without saving anything.")
                run["status"] = "complete"
                self._event(task, f"{task.capitalize()} finished", "complete", (res.text or "")[:400] or None)
            ws = cat.workspace()
            cycle = ws.get("cycle") or {}
            st.changes = cycle.get("changes")
            if cycle.get("status") == "complete":
                st.state = "complete"
                self._maybe_notify(st.changes or {})
            elif not st.runs:
                st.state, st.error_code, st.error = "complete", "no_work_ready", "Nothing to do: the catalog is up to date."
            else:
                st.state, st.error_code, st.error = "incomplete", "max_runs", "The cycle is not finished yet. Resume the update."
        except Stopped:
            st.state, st.error_code, st.error = "incomplete", "stopped", "Stopped. Drafts are kept; resume the update to continue."
        except _Incomplete as e:
            st.state, st.error_code, st.error = "incomplete", e.code, str(e)
        except Exception as e:  # noqa: BLE001 - shown in the console
            st.state, st.error_code, st.error = "failed", "error", str(e)[:400]
        finally:
            with self.board.log.lock:
                st.current = None
                st.finished_at = iso(self.rt.clock())
                self._save_state()
            if record is not None and self.recording is not None:
                self._write_recording(record)
            self.board.release(GROUP)
            self.board.publish(GROUP, st.state)

    def _write_recording(self, path: Path) -> None:
        refs = {}
        for m in self.rt.index.moments_in(None, datetime(1970, 1, 1, tzinfo=timezone.utc), self.rt.clock() + timedelta(days=1)):
            refs.setdefault(iso(m.ts), m.ref)
        self.recording["refs"] = refs
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(self.recording, indent=1, ensure_ascii=False), encoding="utf-8")

    def _maybe_notify(self, changes: dict) -> None:
        if not self.notify or not (changes.get("created") or changes.get("updated")):
            return
        s = self.settings()
        last = s.get("notified_at")
        now = self.rt.clock()
        if last and now - datetime.fromisoformat(last.replace("Z", "+00:00")) < timedelta(days=1):
            return
        self.set_settings(notified_at=iso(now))
        self.notify("A workflow is ready to review")

    # -------------------------------------------------------------- the schedule (the routines board asks)
    def due(self) -> bool:
        if not self.board.is_on(GROUP) or self.running():
            return False
        ws = self.rt.catalog.workspace()
        if not wsm.ready(ws, wsm.DISCOVER, self.rt.clock()):
            return False
        end = ((ws.get("cycle") or {}).get("end"))
        if not end:
            return True
        return self.rt.clock() - datetime.fromisoformat(end.replace("Z", "+00:00")) >= timedelta(hours=self.settings()["schedule_hours"])


class _Incomplete(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def load_recording(path: Path) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))
