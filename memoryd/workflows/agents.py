"""Run the four workflow agents: one discovery cycle at a time, each role when the workspace says it has work.

An agent is Claude Code in headless mode (`claude -p`), with no built-in tools and exactly one MCP server: memoryd,
as its own registered client (workflow_discover, workflow_deepen, workflow_review, workflow_maintain). So every read
goes through the gate (scope, masking, budget, receipt) and every write through the workspace and evidence checks.
It runs with the user's own Claude Code login; the console says plainly that what the scope releases goes to Claude.

The cycle loop mirrors event chaining: after each run, the next role that is ready runs (discover, maintain, deepen,
review), until review closes the cycle, nothing is ready, or the run budget is spent. A run that saves nothing
(its workspace receipt did not move) ends the cycle as incomplete: "missing output".

Recording and replay. A live run can be recorded: every tool call each role made, in order, with the moments' refs.
Replaying a recording re-issues those calls through the same gate and catalog code, so verification, receipts and
the catalog are produced live; only the model's decisions come from the recording. The sample week ships with one.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

from ..db import iso
from . import workspace as wsm

PROMPTS = Path(__file__).parent / "prompts"
ORDER = (wsm.DISCOVER, wsm.MAINTAIN, wsm.DEEPEN, wsm.REVIEW)
LABELS = {wsm.DISCOVER: "Discovering workflows", wsm.DEEPEN: "Investigating workflow evidence",
          wsm.REVIEW: "Reviewing workflow drafts", wsm.MAINTAIN: "Checking feedback and existing workflows"}
NAMES = {t: f"Workflow agent: {t.capitalize()}" for t in wsm.TASKS}
MODELS = {"sonnet": "Claude Sonnet", "opus": "Claude Opus", "haiku": "Claude Haiku"}
RUN_TIMEOUT_S = 900
MAX_RUNS = 16
SERVER = "memory"
_ISO = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$")
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def client_id(task: str) -> str:
    return f"workflow_{task}"


def system_prompt(task: str) -> str:
    return (PROMPTS / "shared.md").read_text(encoding="utf-8") + "\n\n" + (PROMPTS / f"{task}.md").read_text(encoding="utf-8")


def kickoff(task: str, now: datetime) -> str:
    first = ("Start or resume the cycle with workflow_workspace start, then read context." if task == wsm.DISCOVER
             else "Read workflow_workspace context first.")
    return (f"You are the {task} agent. The time now is {iso(now)} (the user's time zone is UTC{now.astimezone().strftime('%z')}). "
            f"{first} Do your role completely, then end with one factual sentence about what you saved.")


def describe_call(tool: str, args: dict) -> str:
    """A short label for the console's activity list. It names at most a search query or a draft title; Forget scrubs both."""
    a = args or {}
    if tool == "workflow_workspace":
        act = a.get("action")
        title = ((a.get("payload") or {}).get("title") or "").strip()
        named = f" “{title[:60]}”" if title else ""
        return {"context": "Reading a draft" if a.get("draft_id") else "Reading a saved workflow" if a.get("workflow_id") else "Reading the workspace",
                "start": "Starting the discovery cycle", "propose": f"Proposing{named} → {a.get('assignee', '')}",
                "handoff": f"Handing{named} to {a.get('assignee', '')}", "publish": f"Publishing{named or ' a draft'}",
                "reject": "Rejecting a draft", "checkpoint": "Saving research notes", "finish": "Finishing"}.get(act, act or "Workspace")
    if tool == "activity_summary":
        return "Reading the activity overview" + (f" for {a['app']}" if a.get("app") else "")
    if tool == "search_memory":
        return f"Searching memory for “{str(a.get('query', ''))[:50]}”"
    if tool == "recent_activity":
        return "Reading a work session" + (f" in {a['app']}" if a.get("app") else "")
    return tool.replace("_", " ")


def scrub_label(label: str) -> str:
    """The content-free part of an activity label: no search query, no draft title."""
    if label.startswith("Searching memory for"):
        return "Searching memory"
    return re.sub(r"\s*“[^”]*”", " a draft", label).replace("a draft a draft", "a draft")


@dataclass
class RunState:
    id: str
    trigger: str
    state: str = "queued"  # queued | processing | complete | incomplete | failed
    started_at: str | None = None
    finished_at: str | None = None
    current: dict | None = None  # {task, label, since}
    activity: list = field(default_factory=list)  # [{at, task, label, status, detail?}]
    runs: list = field(default_factory=list)  # [{task, started, finished, status, calls}]
    changes: dict | None = None
    error: str | None = None
    error_code: str | None = None
    driver: str = "claude-code"
    model: str | None = None

    def to_dict(self) -> dict:
        return {k: v for k, v in self.__dict__.items()}


class Stopped(Exception):
    pass


# ---------------------------------------------------------------------------------------------- drivers
class ClaudeCodeDriver:
    """One headless Claude Code process per agent run, connected only to memoryd's MCP endpoint."""

    name = "claude-code"

    def __init__(self, mcp_url: str, model: str, binary: str | None = None, timeout_s: int = RUN_TIMEOUT_S):
        self.mcp_url, self.model, self.timeout_s = mcp_url, model, timeout_s
        self.binary = binary or os.environ.get("MEMORYLAYER_CLAUDE") or shutil.which("claude") or "/opt/homebrew/bin/claude"
        self.proc: subprocess.Popen | None = None

    def available(self) -> str | None:
        return None if Path(self.binary).exists() or shutil.which(self.binary) else "Claude Code is not installed (the `claude` command)."

    def run(self, task: str, token: str, now: datetime, on_call: Callable[[str, dict], None],
            on_result: Callable[[str, bool, str | None], None], stop: threading.Event) -> dict:
        tmp = Path(tempfile.mkdtemp(prefix="ml-agent-"))
        try:
            cfg = tmp / "mcp.json"
            cfg.write_text(json.dumps({"mcpServers": {SERVER: {"type": "http", "url": self.mcp_url,
                                                                "headers": {"Authorization": f"Bearer {token}"}}}}))
            cfg.chmod(0o600)
            cmd = [self.binary, "-p", kickoff(task, now), "--system-prompt", system_prompt(task), "--model", self.model,
                   "--tools", "", "--mcp-config", str(cfg), "--strict-mcp-config", "--allowedTools", f"mcp__{SERVER}",
                   "--permission-mode", "dontAsk", "--setting-sources", "", "--no-session-persistence",
                   "--output-format", "stream-json", "--verbose"]
            self.proc = subprocess.Popen(cmd, cwd=tmp, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            deadline = time.monotonic() + self.timeout_s
            pending: dict[str, str] = {}
            final = None
            for line in self.proc.stdout:
                if stop.is_set():
                    self.proc.kill()
                    raise Stopped()
                if time.monotonic() > deadline:
                    self.proc.kill()
                    return {"status": "timeout", "final": final}
                try:
                    ev = json.loads(line)
                except ValueError:
                    continue
                for block in ((ev.get("message") or {}).get("content") or []) if isinstance(ev.get("message"), dict) else []:
                    if not isinstance(block, dict):
                        continue
                    if block.get("type") == "tool_use":
                        tool = str(block.get("name", "")).removeprefix(f"mcp__{SERVER}__")
                        pending[block.get("id")] = tool
                        on_call(tool, block.get("input") or {})
                    elif block.get("type") == "tool_result" and block.get("tool_use_id") in pending:
                        ok, err, ids = _result_ok(block.get("content"))
                        on_result(pending.pop(block["tool_use_id"]), ok and not block.get("is_error"), err, ids)
                if ev.get("type") == "result":
                    final = ev.get("result")
            self.proc.wait(timeout=30)
            if stop.is_set():
                raise Stopped()
            err = (self.proc.stderr.read() or "")[-800:] if self.proc.returncode else None
            return {"status": "ok" if self.proc.returncode == 0 else "failed", "final": final, "stderr": err}
        finally:
            self.proc = None
            shutil.rmtree(tmp, ignore_errors=True)

    def kill(self) -> None:
        p = self.proc
        if p and p.poll() is None:
            p.kill()


RETURNED_IDS = ("draft_id", "workflowId")


def returned_ids(body) -> dict:
    """Ids the server minted in a result (a new draft, a new workflow): a recording keeps them so replay can map them."""
    return {k: body[k] for k in RETURNED_IDS if isinstance(body, dict) and isinstance(body.get(k), str)}


def _result_ok(content) -> tuple[bool, str | None, dict]:
    text = content if isinstance(content, str) else " ".join(c.get("text", "") for c in content or [] if isinstance(c, dict))
    try:
        body = json.loads(text)
    except ValueError:
        return True, None, {}
    if isinstance(body, dict) and set(body) == {"result"}:
        body = body["result"]
    if isinstance(body, dict) and (body.get("ok") is False or body.get("decision") in ("deny", "error")):
        return False, str(body.get("error") or body.get("message") or body.get("reason") or "")[:400], {}
    return True, None, returned_ids(body)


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

    def run(self, task: str, token: str, now: datetime, on_call, on_result, stop: threading.Event) -> dict:
        if self.cursor >= len(self.rec["runs"]):
            return {"status": "failed", "final": None, "stderr": "recording exhausted"}
        run = self.rec["runs"][self.cursor]
        self.cursor += 1
        if run["task"] != task:
            return {"status": "failed", "final": None, "stderr": f"replay diverged: expected {run['task']}, the workspace wanted {task}"}
        for call in run["calls"]:
            if stop.is_set():
                raise Stopped()
            args = self.translate(call["args"])
            on_call(call["tool"], args)
            out = call_tool(self.gate, token, call["tool"], args)
            ok = not (isinstance(out, dict) and (out.get("ok") is False or out.get("decision") in ("deny", "error")))
            ids = returned_ids(out) if ok else {}
            for k, old in (call.get("returned") or {}).items():
                if ids.get(k):
                    self.id_map[old] = ids[k]
            on_result(call["tool"], ok, (out or {}).get("error") if isinstance(out, dict) else None, ids)
            if call.get("ok") is not None and call["ok"] != ok:
                return {"status": "failed", "final": None, "stderr": f"replay diverged at {call['tool']}: {(out or {}).get('error')}"}
            if self.pace_s:
                time.sleep(self.pace_s)
        return {"status": "ok", "final": run.get("final")}

    def kill(self) -> None:
        pass


def call_tool(gate, token: str, tool: str, a: dict):
    a = dict(a or {})
    if tool == "workflow_workspace":
        action = a.pop("action", "")
        return gate.workflow_workspace(token, action, **{k: a.get(k) for k in ("expected_revision", "catalog_revision", "draft_id",
                                                                              "workflow_id", "assignee", "payload", "note")})
    purpose = a.pop("purpose", "workflow_mapping")
    if tool == "activity_summary":
        return gate.activity_summary(token, purpose, **{k: a.get(k) for k in ("start", "end", "app", "q", "max_snippets", "max_snippet_chars")})
    if tool == "search_memory":
        return gate.search_memory(token, purpose, a.get("query", ""), a.get("time_range"), a.get("limit"), a.get("start"), a.get("end"), a.get("app"))
    if tool == "recent_activity":
        return gate.recent_activity(token, purpose, a.get("time_range"), a.get("limit"), a.get("start"), a.get("end"), a.get("app"))
    if tool == "find_workflows":
        return gate.find_workflows(token, purpose, a.get("q"), a.get("limit"))
    if tool == "get_workflow":
        return gate.get_workflow(token, purpose, a.get("workflow_id", ""))
    if tool == "my_access":
        return gate.my_access(token)
    return {"ok": False, "error": f"unknown tool {tool}"}


# ---------------------------------------------------------------------------------------------- the runner
class WorkflowAgents:
    def __init__(self, rt, settings_dir: Path, mcp_url: str, notify: Callable[[str], None] | None = None):
        self.rt, self.dir, self.mcp_url, self.notify = rt, Path(settings_dir), mcp_url, notify
        self.dir.mkdir(parents=True, exist_ok=True)
        self.settings_path = self.dir / "settings.json"
        self.state_path = self.dir / "last-run.json"
        self.lock = threading.Lock()
        self.stop_event = threading.Event()
        self.thread: threading.Thread | None = None
        self.driver = None
        self.state: RunState | None = self._load_state()
        self.recording: dict | None = None

    # -------------------------------------------------------------- settings
    def settings(self) -> dict:
        s = {"enabled": False, "model": "sonnet", "schedule_hours": 24, "notified_at": None}
        if self.settings_path.exists():
            s.update(json.loads(self.settings_path.read_text(encoding="utf-8")))
        return s

    def set_settings(self, **changes) -> dict:
        s = self.settings()
        if "model" in changes and changes["model"] not in MODELS:
            raise ValueError(f"model must be one of {sorted(MODELS)}")
        if "schedule_hours" in changes and not 1 <= int(changes["schedule_hours"]) <= 168:
            raise ValueError("schedule_hours must be 1..168")
        s.update({k: v for k, v in changes.items() if v is not None})
        self.settings_path.write_text(json.dumps(s, indent=1), encoding="utf-8")
        if changes.get("enabled") is False:
            for t in wsm.TASKS:  # turning discovery off revokes the agents' access
                self.rt.clients.revoke(client_id(t))
        return s

    def _load_state(self) -> RunState | None:
        if not self.state_path.exists():
            return None
        try:
            d = json.loads(self.state_path.read_text(encoding="utf-8"))
            return RunState(**d)
        except (ValueError, TypeError):
            return None

    def _save_state(self) -> None:
        if self.state is not None:
            self.state_path.write_text(json.dumps(self.state.to_dict(), indent=1), encoding="utf-8")

    def running(self) -> bool:
        return self.thread is not None and self.thread.is_alive()

    def status(self) -> dict:
        cat = self.rt.catalog.read()
        ws = cat["agentWorkspace"]
        now = self.rt.clock()
        drafts = sorted((ws.get("drafts") or {}).values(), key=lambda d: d.get("version", 0))
        return {
            "settings": self.settings(), "models": MODELS, "running": self.running(),
            "run": self.state.to_dict() if self.state else None,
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
        with self.lock:
            if self.running():
                return self.state.to_dict()
            s = self.settings()
            self.stop_event.clear()
            self.driver = driver or ClaudeCodeDriver(self.mcp_url, s["model"])
            self.state = RunState(id=str(uuid.uuid4()), trigger=trigger, driver=self.driver.name,
                                  model=None if self.driver.name == "replay" else s["model"])
            self.recording = {"recorded_at": iso(self.rt.clock()), "model": s["model"], "runs": []} if record else None
            self._save_state()
            self.thread = threading.Thread(target=self._cycle, args=(record,), name="workflow-agents", daemon=True)
            self.thread.start()
            return self.state.to_dict()

    def wait(self, timeout: float | None = None) -> dict:
        if self.thread:
            self.thread.join(timeout)
        return self.state.to_dict() if self.state else {}

    def stop(self) -> dict:
        self.stop_event.set()
        self.rt.catalog.pause()
        if self.driver:
            self.driver.kill()
        if self.thread:
            self.thread.join(10)
        return self.state.to_dict() if self.state else {}

    def forget(self) -> bool:
        """Owner forget: the last run's log keeps its shape, but search queries, draft titles and closing notes go."""
        st = self.state
        if st is None or not st.activity:
            return False
        for e in st.activity + ([st.current] if st.current else []):
            e.pop("detail", None)
            e["label"] = scrub_label(e.get("label") or "")
        self._save_state()
        return True

    def _event(self, task: str, label: str, status: str = "running", detail: str | None = None) -> None:
        st = self.state
        item = {"at": iso(self.rt.clock()), "task": task, "label": label, "status": status}
        if detail:
            item["detail"] = detail
        st.activity.append(item)
        del st.activity[:-200]
        self._save_state()

    def _tokens(self) -> dict:
        return {t: self.rt.clients.mint(client_id(t), NAMES[t]) for t in wsm.TASKS}

    def _cycle(self, record: Path | None) -> None:
        st = self.state
        st.state, st.started_at = "processing", iso(self.rt.clock())
        self._save_state()
        cat = self.rt.catalog
        try:
            problem = self.driver.available()
            if problem:
                raise RuntimeError(problem)
            tokens = self._tokens()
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
                st.runs.append(run)
                st.current = {"task": task, "label": LABELS[task], "since": iso(now)}
                self._event(task, LABELS[task], "running")
                calls: list = []

                def on_call(tool, args, task=task, calls=calls, run=run):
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

                out = self.driver.run(task, tokens[task], now, on_call, on_result, self.stop_event)
                run["finished"] = iso(self.rt.clock())
                if self.recording is not None:
                    self.recording["runs"].append({"task": task, "calls": calls, "final": out.get("final")})
                after = ((cat.workspace().get("receipts") or {}).get(task) or {}).get("revision", 0)
                if out["status"] == "timeout":
                    run["status"] = "timeout"
                    raise _Incomplete("timeout", f"The {task} agent ran out of time.")
                if out["status"] != "ok":
                    run["status"] = "failed"
                    raise _Incomplete("agent_failed", f"The {task} agent stopped: {(out.get('stderr') or '').strip()[:300]}")
                if after == before:
                    run["status"] = "missing_output"
                    raise _Incomplete("missing_output", f"The {task} agent finished without saving anything.")
                run["status"] = "complete"
                self._event(task, f"{task.capitalize()} finished", "complete", (out.get("final") or "")[:400] or None)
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
            st.current = None
            st.finished_at = iso(self.rt.clock())
            self._save_state()
            if record is not None and self.recording is not None:
                self._write_recording(record)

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

    # -------------------------------------------------------------- the schedule
    def due(self) -> bool:
        s = self.settings()
        if not s["enabled"] or self.running():
            return False
        ws = self.rt.catalog.workspace()
        if not wsm.ready(ws, wsm.DISCOVER, self.rt.clock()):
            return False
        end = ((ws.get("cycle") or {}).get("end"))
        if not end:
            return True
        return self.rt.clock() - datetime.fromisoformat(end.replace("Z", "+00:00")) >= timedelta(hours=s["schedule_hours"])

    def schedule_loop(self, stop: threading.Event, every_s: float = 60.0) -> None:
        while not stop.wait(every_s):
            try:
                if self.due():
                    self.run_now("schedule")
            except Exception:  # keep serving
                pass


class _Incomplete(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def load_recording(path: Path) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))
