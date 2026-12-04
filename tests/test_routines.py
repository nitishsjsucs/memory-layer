"""Routines: one file declares one of Memory Layer's own agents, and one runner runs it.

The lifecycle tests run a fake `claude` (a script this file writes; MEMORYLAYER_CLAUDE points at it, as the real
binary is overridden) that prints stream-json, hangs silently, floods stderr, ignores SIGTERM or leaves a child behind.
Each test then checks the process table, the temp folder and the run's token. The real Claude Code is never started.
"""

import dataclasses
import json
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from memoryd.clients import ClientRegistry
from memoryd.config import REPO_ROOT
from memoryd.policy import load_policy
from memoryd.routines import ClaudeAsk, ClaudeCode, Outcome, Root, ask, default_roots, load, run
from memoryd.routines.process import live
from memoryd.routines.runner import TEMP_PREFIX
from memoryd.server import build_app
from memoryd.tools import REGISTRY
from memoryd.workflows.agents import system_prompt

from .conftest import NOW
from .test_workflows import ScriptedDriver, at, make_rt

PURPOSES = load_policy(REPO_ROOT / "policy" / "policy.yaml").purposes
BUILTIN = load(default_roots(None), purposes=PURPOSES).routines
TASKS = ("discover", "deepen", "review", "maintain")

FAKE = r'''
import json, os, signal, subprocess, sys, time
out, mode = os.environ["FAKE_CLAUDE_OUT"], os.environ.get("FAKE_CLAUDE_MODE", "normal")

def note(name, value):
    with open(os.path.join(out, name + ".tmp"), "w") as f:
        f.write(str(value))
    os.replace(os.path.join(out, name + ".tmp"), os.path.join(out, name))

def emit(ev):
    print(json.dumps(ev), flush=True)

note("argv.json", json.dumps(sys.argv[1:]))
note("env.json", json.dumps(dict(os.environ)))
note("cwd", os.getcwd())
if "--mcp-config" in sys.argv:
    cfg = json.load(open(sys.argv[sys.argv.index("--mcp-config") + 1]))
    note("token", cfg["mcpServers"]["memory"]["headers"]["Authorization"].split()[-1])
RESULT = {"type": "result", "subtype": "success", "is_error": False, "result": "Saved nothing.", "duration_ms": 1234,
          "duration_api_ms": 1000, "num_turns": 3, "total_cost_usd": 0.0421,
          "usage": {"input_tokens": 10, "output_tokens": 20, "cache_read_input_tokens": 30, "cache_creation_input_tokens": 40}}
if mode == "stubborn":
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
if mode in ("child", "child_exit"):
    c = subprocess.Popen([sys.executable, "-c", "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(3600)"])
    note("child", c.pid)
note("pid", os.getpid())
if mode == "normal":
    emit({"type": "system", "subtype": "init"})
    emit({"type": "assistant", "message": {"content": [{"type": "text", "text": "Looking."}, {"type": "tool_use", "id": "t1",
          "name": "mcp__memory__search_memory", "input": {"query": "refund", "purpose": "workflow_mapping"}}]}})
    emit({"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "t1",
          "content": [{"type": "text", "text": json.dumps({"decision": "allow", "items": []})}]}]}})
    emit({"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "t2", "name": "mcp__memory__workflow_workspace",
          "input": {"action": "context"}}]}})
    emit({"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "t2",
          "content": json.dumps({"ok": False, "error": "no cycle yet"})}]}})
    emit(RESULT)
elif mode == "flood":
    for _ in range(160):  # 10 MB, far past a pipe's buffer: a parent that never reads stderr deadlocks here
        sys.stderr.write("x" * 65536)
    sys.stderr.write("THE-END-OF-STDERR")
    sys.stderr.flush()
    emit(RESULT)
elif mode == "fail":
    sys.stderr.write("something broke\n")
    sys.exit(3)
elif mode == "child_exit":
    emit(RESULT)  # and exit, leaving the child behind
elif mode == "json":
    print(json.dumps({"type": "result", "is_error": False, "result": "", "structured_output": {"name": "refunds"}}))
else:  # hang, stubborn, child: silent until killed
    time.sleep(3600)
'''


@pytest.fixture
def fake(tmp_path, monkeypatch):
    """The fake binary, and a folder where it writes what it saw (argv, env, cwd, token, pids)."""
    out = tmp_path / "fake-out"
    out.mkdir()
    script = tmp_path / "claude"
    script.write_text(f"#!{sys.executable}\n{FAKE}")
    script.chmod(0o755)
    monkeypatch.setenv("MEMORYLAYER_CLAUDE", str(script))
    monkeypatch.setenv("FAKE_CLAUDE_OUT", str(out))
    monkeypatch.setenv("MEMORYLAYER_CAPTURE_KEY", "cap_secret_must_not_reach_claude")

    class Fake:
        path, seen = script, out

        def mode(self, m):
            monkeypatch.setenv("FAKE_CLAUDE_MODE", m)

        def read(self, name, timeout=10.0):
            p = out / name
            deadline = time.monotonic() + timeout
            while not p.exists():
                assert time.monotonic() < deadline, f"the fake never wrote {name}"
                time.sleep(0.02)
            return p.read_text()

        def pid(self, name="pid"):
            return int(self.read(name))

    return Fake()


def gone(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    return False


def assert_clean(fake, clients, *pids):
    """Nothing left: every process gone, the temp folder removed, the run's token refused."""
    for pid in pids:
        assert gone(pid), f"process {pid} is still running"
    assert not Path(fake.read("cwd")).exists()
    assert clients.authenticate(fake.read("token")) is None
    assert not live()


@pytest.fixture
def clients(tmp_path):
    return ClientRegistry(tmp_path / "clients.json")


def discover(**changes):
    return dataclasses.replace(BUILTIN["workflow-discover"], **changes)


def go(routine, clients, **kw):
    return run(routine, kw.pop("kickoff", "Go."), clients=clients, mcp_url="http://127.0.0.1:9/mcp", **kw)


# ---------------------------------------------------------------------------------------------- the process
def test_a_normal_run_reports_its_calls_text_and_cost_and_leaves_nothing(fake, clients):
    fake.mode("normal")
    seen, texts = [], []
    res = go(BUILTIN["workflow-discover"], clients, on_call=lambda t, a: seen.append((t, a)),
             on_result=lambda t, ok, err, ids: seen.append((t, ok, err)), on_text=texts.append)
    assert res.ended == "finished" and res.text == "Saved nothing." and res.error is None
    assert seen == [("search_memory", {"query": "refund", "purpose": "workflow_mapping"}), ("search_memory", True, None),
                    ("workflow_workspace", {"action": "context"}), ("workflow_workspace", False, "no cycle yet")]
    assert [c["ok"] for c in res.calls] == [True, False] and res.calls[1]["error"] == "no cycle yet" and texts == ["Looking."]
    assert res.cost == {"duration_ms": 1234, "duration_api_ms": 1000, "turns": 3, "input_tokens": 10, "output_tokens": 20,
                        "cache_read_tokens": 30, "cache_write_tokens": 40, "usd": 0.0421}
    argv = json.loads(fake.read("argv.json"))
    # every isolation flag, the routine's prompt unchanged, and exactly its tools: the others are removed from context
    flag = lambda name: argv[argv.index(name) + 1]  # noqa: E731
    assert argv[:2] == ["-p", "Go."] and flag("--system-prompt") == system_prompt("discover") and flag("--model") == "sonnet"
    assert flag("--tools") == "" and "--strict-mcp-config" in argv and flag("--permission-mode") == "dontAsk"
    assert flag("--setting-sources") == "" and "--no-session-persistence" in argv and flag("--output-format") == "stream-json"
    allowed = flag("--allowedTools").split(",")
    assert allowed == [f"mcp__memory__{t}" for t in ("activity_summary", "recent_activity", "search_memory", "workflow_workspace")]
    removed = set(flag("--disallowedTools").split(","))
    assert removed == {f"mcp__memory__{t.name}" for t in REGISTRY.visible_to("workflow_discover")} - set(allowed)
    env = json.loads(fake.read("env.json"))
    assert not [k for k in env if k.startswith("MEMORYLAYER_")] and env["ENABLE_CLAUDEAI_MCP_SERVERS"] == "false"
    assert Path(fake.read("cwd")).name.startswith(TEMP_PREFIX)
    assert_clean(fake, clients, fake.pid())


def test_the_token_works_during_the_run_and_never_after(fake, clients):
    fake.mode("hang")
    stop = threading.Event()
    t = threading.Thread(target=lambda: go(BUILTIN["workflow-review"], clients, stop=stop))
    t.start()
    token = fake.read("token")
    assert clients.authenticate(token) == "workflow_review"
    cfg = Path(fake.read("cwd")) / "mcp.json"
    assert cfg.stat().st_mode & 0o777 == 0o600 and Path(fake.read("cwd")).stat().st_mode & 0o777 == 0o700
    stop.set()
    t.join(10)
    assert not t.is_alive()
    assert_clean(fake, clients, fake.pid())


def test_a_silent_hang_is_killed_at_the_timeout(fake, clients):
    fake.mode("hang")
    t0 = time.monotonic()
    res = go(discover(timeout_s=1), clients, driver=ClaudeCode(grace_s=0.5))
    assert res.ended == "timed_out" and "1 s limit" in res.error and time.monotonic() - t0 < 4
    assert_clean(fake, clients, fake.pid())


def test_a_stderr_flood_never_blocks_and_a_failure_keeps_the_tail(fake, clients):
    fake.mode("flood")
    res = go(discover(timeout_s=20), clients)
    assert res.ended == "finished" and res.text == "Saved nothing."
    assert_clean(fake, clients, fake.pid())
    fake.mode("fail")
    res = go(BUILTIN["workflow-discover"], clients)
    assert res.ended == "failed" and "something broke" in res.error


def test_a_process_that_ignores_sigterm_is_killed(fake, clients):
    fake.mode("stubborn")
    stop = threading.Event()
    threading.Timer(0.5, stop.set).start()
    res = go(BUILTIN["workflow-discover"], clients, driver=ClaudeCode(grace_s=0.3), stop=stop)
    assert res.ended == "stopped"
    assert_clean(fake, clients, fake.pid())


@pytest.mark.parametrize("mode", ["child", "child_exit"])
def test_a_child_it_spawned_is_gone_too(fake, clients, mode):
    """Killed with its parent (child), or left behind by a parent that exited normally (child_exit). The child
    ignores SIGTERM, so only the escalation reaches it."""
    fake.mode(mode)
    stop = threading.Event()
    if mode == "child":
        threading.Thread(target=lambda: (fake.read("pid"), stop.set())).start()
    res = go(BUILTIN["workflow-discover"], clients, driver=ClaudeCode(grace_s=0.3), stop=stop)
    assert res.ended == ("stopped" if mode == "child" else "finished")
    assert_clean(fake, clients, fake.pid(), fake.pid("child"))


def test_shutdown_during_a_run_leaves_no_process(fake, tmp_path, monkeypatch):
    """memoryd stops (Runtime.stop) while the workflow agents' cycle runs: it returns only when the process is gone."""
    monkeypatch.delenv("MEMORYLAYER_POLICY", raising=False)
    fake.mode("child")
    rt = make_rt(tmp_path / "home")
    rt.agents.run_now("manual")
    pid, child = fake.pid(), fake.pid("child")
    assert rt.agents.running() and rt.routines.busy() == "workflows"
    rt.stop()
    assert gone(pid) and gone(child) and not live()
    assert not Path(fake.read("cwd")).exists() and rt.clients.authenticate(fake.read("token")) is None
    rt.agents.wait(5)
    assert rt.agents.state.error_code == "stopped" and rt.routines.log.last("workflow-discover")["state"] == "stopped"
    with pytest.raises(ValueError, match="shutting down"):
        rt.agents.run_now("manual")


def test_a_hard_killed_memoryds_token_and_folder_do_not_survive_the_next_start(tmp_path, monkeypatch):
    monkeypatch.delenv("MEMORYLAYER_POLICY", raising=False)
    home = tmp_path / "home"
    rt = make_rt(home)
    token = rt.clients.mint("workflow_deepen", "left by a killed memoryd")
    stale = Path(subprocess.run([sys.executable, "-c", f"import tempfile; print(tempfile.mkdtemp(prefix='{TEMP_PREFIX}999999-'))"],
                                capture_output=True, text=True).stdout.strip())  # pid 999999: not running
    (stale / "mcp.json").write_text("{}")
    rec = rt.routines.log.begin("workflow-deepen", trigger="manual", driver="claude-code", model="sonnet", started_at="2026-12-01T10:00:00Z")
    rt2 = make_rt(home)
    assert rt2.clients.authenticate(token) is None and not stale.exists()
    assert rt2.routines.log.last("workflow-deepen")["id"] == rec["id"] and rt2.routines.log.last("workflow-deepen")["state"] == "stopped"


# ---------------------------------------------------------------------------------------------- ask
def test_ask_refuses_without_receipt_details_and_writes_the_receipt_first(tmp_path, monkeypatch):
    monkeypatch.delenv("MEMORYLAYER_POLICY", raising=False)
    rt = make_rt(tmp_path)
    receipts = rt.ledger.receipts
    calls = []

    def driver(system, user, schema, model):
        calls.append(receipts.read(1, newest_first=True)[0])  # what the ledger held when the model started
        return {"name": "x"}

    before = receipts.count()
    good = {"ts": "2026-12-03T10:00:00Z", "tool": "draft_workflow", "client_id": "owner", "reason": "owner_request",
            "released": [{"ref": "ocr:1", "ts": None, "chars": 12}], "derived_from": {"workflow_id": "wf-1", "chars": 40}}
    for bad in (None, {}, {**good, "released": None}, {**good, "derived_from": {}}, {**good, "released": [{"ref": "ocr:1"}]},
                {**good, "released": [{"ref": "ocr:1", "chars": 3, "text": "secret"}]}):
        with pytest.raises(ValueError):
            ask("sys", "user", schema={}, model="sonnet", receipt=bad, receipts=receipts, driver=driver)
    with pytest.raises(ValueError, match="receipt log"):
        ask("sys", "user", schema={}, model="sonnet", receipt=good, receipts=None, driver=driver)
    assert calls == [] and receipts.count() == before  # nothing was sent, nothing was written
    assert ask("sys", "user", schema={}, model="haiku", receipt=good, receipts=receipts, driver=driver) == {"name": "x"}
    [first] = calls
    assert first["tool"] == "draft_workflow" and first["sent_to_model"] is True and first["model"] == "haiku"
    assert first["released"] == good["released"] and receipts.count() == before + 1


def test_ask_runs_claude_with_no_tools_in_its_own_group(fake, clients):
    fake.mode("json")
    out = ClaudeAsk()("sys", "Draft this.", {"type": "object"}, "sonnet")
    assert out == {"name": "refunds"}
    argv = json.loads(fake.read("argv.json"))
    assert argv[:2] == ["-p", "Draft this."] and argv[argv.index("--tools") + 1] == "" and "--strict-mcp-config" in argv
    assert "--mcp-config" not in argv and argv[argv.index("--output-format") + 1] == "json"
    assert gone(fake.pid()) and not Path(fake.read("cwd")).exists() and not live()
    fake.mode("hang")
    with pytest.raises(RuntimeError, match="within 1 s"):
        ClaudeAsk(timeout_s=1, grace_s=0.3)("sys", "Draft this.", {}, "sonnet")
    assert gone(fake.pid()) and not live()


# ---------------------------------------------------------------------------------------------- declarations
ROUTINE = """---
id: {id}
name: "A test routine"
client_id: {client}
purpose: {purpose}
tools: {tools}
model: sonnet
timeout: 60
schedule: {schedule}
on_by_default: false
{extra}---
You are a test routine.
"""


def write_routine(root: Path, rid: str, *, client="workflow_tester", purpose="workflow_mapping", tools="[search_memory]",
                  schedule="every 1h", extra="", text=None) -> Path:
    (root / rid).mkdir(parents=True, exist_ok=True)
    p = root / rid / "routine.md"
    p.write_text(text if text is not None else ROUTINE.format(id=rid, client=client, purpose=purpose, tools=tools,
                                                               schedule=schedule, extra=extra))
    return p


def test_the_workflow_agents_are_declared_as_routines_and_send_the_same_prompts():
    assert sorted(BUILTIN) == sorted(f"workflow-{t}" for t in TASKS)
    for t in TASKS:
        r = BUILTIN[f"workflow-{t}"]
        assert r.prompt == system_prompt(t)  # byte for byte, still assembled from prompts/shared.md and the role's file
        assert r.client_id == f"workflow_{t}" and r.purpose == "workflow_mapping" and r.group == "workflows"
        assert r.tools == ("activity_summary", "recent_activity", "search_memory", "workflow_workspace")
        assert r.timeout_s == 900 and r.model == "sonnet" and r.on_by_default is False and r.schedule == "every 24h"


def test_a_bad_routine_file_is_refused_with_a_reason_and_never_half_loaded(tmp_path):
    root = tmp_path / "routines"
    write_routine(root, "good")
    write_routine(root, "outside", client="cursor")
    write_routine(root, "unknown-tool", client="workflow_t2", tools="[search_memory, delete_everything]")
    write_routine(root, "not-callable", client="workflow_t3", tools="[workflow_workspace]")
    write_routine(root, "bad-purpose", client="workflow_t4", purpose="read_everything")
    write_routine(root, "typo", client="workflow_t5", extra="timout: 5\n")
    write_routine(root, "escape", client="workflow_t6", extra="prompt_files: [../good/routine.md]\n")
    write_routine(root, "same-client", client="workflow_tester")
    write_routine(root, "bad-schedule", client="workflow_t7", schedule="sometimes")
    write_routine(root, "wrong-folder", text=ROUTINE.format(id="other-name", client="workflow_t8", purpose="workflow_mapping",
                                                            tools="[search_memory]", schedule="manual", extra=""))
    write_routine(root, "workflow-discover", client="workflow_t9")  # an owner's routine cannot replace a built-in one
    out = load([Root(REPO_ROOT / "memoryd" / "routines" / "builtin", "builtin"), Root(root, "owner")], purposes=PURPOSES)
    assert sorted(out.routines) == sorted([*BUILTIN, "good"])
    reasons = {r["id"]: r["reason"] for r in out.refused}
    assert "not one of Memory Layer's own agents" in reasons["outside"]
    assert "'delete_everything' is not in the tool registry" in reasons["unknown-tool"]
    assert "'workflow_workspace' may not be called by workflow_t3" in reasons["not-callable"]
    assert "not in the policy" in reasons["bad-purpose"] and "unknown field(s): timout" in reasons["typo"]
    assert "outside its routine folder" in reasons["escape"] and "already used by routine 'good'" in reasons["same-client"]
    assert "schedule must be" in reasons["bad-schedule"] and "must be the name of its folder" in reasons["wrong-folder"]
    assert "already declared" in reasons["workflow-discover"] and len(reasons) == 10
    assert out.routines["good"].prompt == "You are a test routine.\n" and out.routines["good"].every_s == 3600


# ---------------------------------------------------------------------------------------------- the board
class Held:
    """A scripted driver that calls one tool with a query, then holds the run open until released (or stopped)."""

    name = "scripted"

    def __init__(self, rt, query="ORD-20911 refund"):
        self.rt, self.query = rt, query
        self.started, self.release, self.tokens = threading.Event(), threading.Event(), []

    def available(self):
        return None

    def run(self, s):
        from memoryd.workflows.agents import call_tool

        self.tokens.append(s.token)
        s.on_call("search_memory", {"query": self.query, "purpose": "workflow_mapping"})
        out = call_tool(self.rt.gate, s.token, "search_memory", {"query": self.query, "purpose": "workflow_mapping"})
        s.on_result("search_memory", out.get("decision") == "allow", None, {})
        self.started.set()
        while not (self.release.is_set() or s.stop.is_set()):
            time.sleep(0.01)
        return Outcome("stopped" if s.stop.is_set() else "finished", "Searched for ORD-20911 and saved it.",
                       cost={"usd": 0.01, "turns": 2})


@pytest.fixture
def owned(tmp_path, monkeypatch):
    """A runtime whose data folder holds one routine the owner approved: hourly, off by default."""
    monkeypatch.delenv("MEMORYLAYER_POLICY", raising=False)
    home = tmp_path / "home"
    write_routine(home / "routines", "hourly-check", client="workflow_hourly")
    rt = make_rt(home)
    held = Held(rt)
    rt.routines.driver_factory = lambda: held
    return rt, held


def test_a_switched_off_routine_does_not_run_on_schedule_and_its_token_is_revoked(owned):
    rt, held = owned
    q = rt.events.subscribe()
    assert not rt.routines.is_on("hourly-check") and rt.routines.tick() is None  # off by default: stays off
    rt.routines.configure("hourly-check", on=True)
    rt.ledger.pause.pause(rt.clock(), 15)
    assert rt.routines.tick() is None  # never while memory is paused
    rt.ledger.pause.resume()
    assert rt.routines.tick() == "hourly-check"
    assert held.started.wait(5) and rt.clients.authenticate(held.tokens[-1]) == "workflow_hourly"
    view = rt.routines.view(rt.routines.get("hourly-check"))
    assert view["state"] == "running" and view["on"] and rt.routines.busy() == "hourly-check"
    # one model-using run at a time: the workflow cycle and the scheduler wait
    with pytest.raises(ValueError, match="A test routine is running"):
        rt.agents.run_now("manual")
    assert rt.routines.tick() is None
    rt.routines.configure("hourly-check", on=False)  # off: stopped now, its token revoked
    assert rt.clients.authenticate(held.tokens[-1]) is None and rt.routines.running() == [] and rt.routines.busy() is None
    last = rt.routines.log.last("hourly-check")
    assert last["state"] == "stopped" and last["calls"] == 1 and last["cost"] == {"usd": 0.01, "turns": 2}
    assert rt.routines.tick() is None
    events = []
    while not q.empty():
        e = q.get_nowait()
        if e["kind"] == "routine":
            assert set(e) == {"seq", "kind", "at", "routine", "state"}
            events.append((e["routine"], e["state"]))
    assert events == [("hourly-check", "on"), ("hourly-check", "running"), ("hourly-check", "stopped"), ("hourly-check", "off")]


def test_a_due_routine_runs_once_per_interval_and_says_what_it_cost(owned):
    rt, held = owned
    rt.routines.configure("hourly-check", on=True)
    held.release.set()
    assert rt.routines.tick() == "hourly-check"
    rt.routines.wait("hourly-check", 5)
    assert rt.routines.tick() is None  # ran within the hour
    view = rt.routines.status()["routines"][-1]
    assert view["id"] == "hourly-check" and view["last_run"]["state"] == "finished" and view["last_run"]["cost"]["usd"] == 0.01
    assert view["last_run"]["note"] == "Searched for ORD-20911 and saved it." and view["next_due"]
    assert rt.clients.authenticate(held.tokens[-1]) is None  # revoked when it finished


def test_forget_scrubs_every_routines_log(owned):
    rt, held = owned
    held.release.set()
    rt.routines.start("hourly-check")
    rt.routines.wait("hourly-check", 5)
    rt.agents.run_now("manual", driver=ScriptedDriver(rt))
    assert rt.agents.wait(30)["state"] == "complete"
    raw = rt.routines.log.path.read_text()
    assert "ORD-20911" in raw and "review done" in raw  # a quoted query and a closing note
    shape = {r: [(x["id"], x["state"], x["calls"], len(x["activity"])) for x in rt.routines.log.runs(r)]
             for r in ("hourly-check", "workflow-discover", "workflow-review")}
    rt.forget(at(-4, "00:00:00"), at(-4, "23:59:59"))
    raw = rt.routines.log.path.read_text()
    assert "ORD-20911" not in raw and "review done" not in raw and "“" not in raw and '"detail"' not in raw
    assert {r: [(x["id"], x["state"], x["calls"], len(x["activity"])) for x in rt.routines.log.runs(r)] for r in shape} == shape
    assert rt.routines.log.last("hourly-check")["activity"][0]["label"] == "Searching memory"
    assert all(x["note"] is None for r in shape for x in rt.routines.log.runs(r))


def test_the_old_last_run_log_and_settings_move_into_the_routines_store(tmp_path, monkeypatch):
    monkeypatch.delenv("MEMORYLAYER_POLICY", raising=False)
    home = tmp_path / "home"
    wf = home / "workflows"
    wf.mkdir(parents=True)
    old = {"id": "r-1", "trigger": "schedule", "state": "complete", "started_at": "2026-12-01T10:00:00Z",
           "finished_at": "2026-12-01T10:20:00Z", "current": None, "runs": [{"task": "discover", "status": "complete", "calls": 3}],
           "activity": [{"at": "2026-12-01T10:01:00Z", "task": "discover", "label": "Searching memory for “ORD-1”", "status": "running"}],
           "changes": {"created": 1, "updated": 0}, "error": None, "error_code": None, "driver": "claude-code", "model": "opus"}
    (wf / "last-run.json").write_text(json.dumps(old))
    (wf / ".last-run.json.abc.tmp").write_text("{torn")
    (wf / "settings.json").write_text(json.dumps({"enabled": True, "model": "opus", "schedule_hours": 12, "notified_at": "2026-12-01T11:00:00Z"}))
    rt = make_rt(home)
    assert not (wf / "last-run.json").exists() and not list(wf.glob(".last-run.json*"))
    assert rt.agents.state.to_dict() == old and json.loads((home / "routines" / "runs.json").read_text())["cycles"]["workflows"] == old
    assert rt.agents.settings() == {"enabled": True, "model": "opus", "schedule_hours": 12, "notified_at": "2026-12-01T11:00:00Z"}
    assert json.loads((wf / "settings.json").read_text()) == {"notified_at": "2026-12-01T11:00:00Z"}
    assert [s["name"] for s in rt.stores.describe()][-1] == "routines"
    rt.agents.set_settings(enabled=False, schedule_hours=6)
    assert rt.routines.status()["routines"][0]["on"] is False and rt.routines.schedule_for("workflows") == "every 6h"


def test_routines_over_the_control_api(owned):
    rt, held = owned
    held.release.set()
    c = TestClient(build_app(rt, "mlc_t"), base_url="http://127.0.0.1:7341", headers={"Authorization": "Bearer mlc_t"})
    out = c.get("/v1/routines").json()
    assert [r["id"] for r in out["routines"]] == ["workflow-deepen", "workflow-discover", "workflow-maintain", "workflow-review",
                                                 "hourly-check"]
    one = out["routines"][1]
    assert one["switch"] == "workflows" and one["on"] is False and one["schedule"] == "every 24h" and one["last_run"] is None
    assert one["tools"] and "prompt" not in one and out["refused"] == [] and out["running"] is None
    assert c.post("/v1/routines/workflow-discover/switch", json={"on": True}).json()["on"] is True
    assert c.get("/v1/workflows/agents").json()["settings"]["enabled"] is True  # one switch for the group
    assert c.post("/v1/routines/workflow-discover/switch", json={"on": "yes"}).status_code == 400
    assert c.post("/v1/routines/nope/start").status_code == 404
    started = c.post("/v1/routines/hourly-check/start").json()
    assert started["id"] == "hourly-check"
    rt.routines.wait("hourly-check", 5)
    full = c.get("/v1/routines/hourly-check").json()
    assert full["prompt"] == "You are a test routine.\n" and full["runs"][0]["activity"][0]["label"].startswith("Searching memory")
    assert c.post("/v1/routines/hourly-check/stop").json()["state"] == "idle"
