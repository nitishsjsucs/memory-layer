"""The one runner for Memory Layer's own agents: `run` a routine as headless Claude Code, or `ask` one structured
question with no tools.

`run(routine, kickoff, …)` starts one Claude Code process for one routine and returns a RunResult: how it ended
(finished, failed, timed_out, stopped), its closing text, every tool call with its outcome (also reported as it
happens), and what the run cost when the CLI says so. What it guarantees, however the run ends:
  - a token minted for this run alone and for the routine's tools alone (memoryd lists and runs nothing else for it),
    revoked when it ends; the MCP config holding it lives in a private temp folder that is removed;
  - nothing memory-derived on the command line, where any process on the machine can read it: the kickoff goes in on
    standard input and the system prompt in a file in that private folder;
  - a wall-clock timeout that fires even when the process is silent; stderr always drained;
  - the process in its own group, ended as a group (process.py), so nothing it started is left running;
  - the model may call exactly the routine's tools: memoryd's server lists only those for the run's token, built-in
    tools and slash commands are off, and anything not allowed is denied without asking.

`ask(system, user, schema=…, model=…, receipt=…, receipts=…)` sends memory-derived text to a model, so it cannot be
called without the receipt: the caller says what is sent (the source, the references and sizes), and ask writes that
receipt before the model starts, or refuses.

Both take a driver. The default drivers start Claude Code (the binary is `MEMORYLAYER_CLAUDE`, else `claude` on the
PATH); tests and the sandbox's replay pass scripted or recorded ones, so nothing here needs the owner's login to test.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Protocol

from .declaration import Routine
from .process import EOF, Process

SERVER = "memory"  # the MCP server's name in the config, so tools are mcp__memory__<tool>
TEMP_PREFIX = "ml-routine-"
ENDED = ("finished", "failed", "timed_out", "stopped")

OnCall = Callable[[str, dict], None]
OnResult = Callable[[str, bool, "str | None", dict], None]
OnText = Callable[[str], None]


def claude_binary() -> str:
    return os.environ.get("MEMORYLAYER_CLAUDE") or shutil.which("claude") or "/opt/homebrew/bin/claude"


def child_env() -> dict:
    """The environment Claude Code runs in: the owner's, without memoryd's own settings (the capture key among them),
    and with claude.ai's own connectors and non-essential traffic off, so the server memoryd names is the only one."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("MEMORYLAYER_")}
    env["ENABLE_CLAUDEAI_MCP_SERVERS"] = "false"
    env["CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"] = "1"
    return env


# ---------------------------------------------------------------------------------------------- results
@dataclass
class RunResult:
    routine: str
    ended: str  # finished | failed | timed_out | stopped
    text: str | None = None  # the closing text
    calls: list[dict] = field(default_factory=list)  # [{tool, args, ok?, error?, returned?}] in call order
    cost: dict | None = None  # {duration_ms, duration_api_ms, turns, input_tokens, output_tokens, cache_read_tokens, cache_write_tokens, usd}
    error: str | None = None

    def to_dict(self) -> dict:
        return dict(self.__dict__)


@dataclass
class Outcome:
    """What a driver reports; the runner adds the calls it saw."""

    ended: str
    text: str | None = None
    error: str | None = None
    cost: dict | None = None


@dataclass
class Session:
    """One run as a driver sees it. The callbacks are the runner's: they record each call, then tell the caller."""

    routine: Routine
    kickoff: str
    token: str
    model: str
    mcp_url: str
    stop: threading.Event
    on_call: OnCall
    on_result: OnResult
    on_text: OnText


class Driver(Protocol):
    name: str

    def available(self) -> str | None: ...  # None, or why it cannot run

    def run(self, session: Session) -> Outcome: ...


def cost_of(ev: dict) -> dict | None:
    """The cost fields of Claude Code's closing `result` event, under our names; None when it reports none."""
    if not isinstance(ev, dict):
        return None
    usage = ev.get("usage") if isinstance(ev.get("usage"), dict) else {}
    out = {"duration_ms": ev.get("duration_ms"), "duration_api_ms": ev.get("duration_api_ms"), "turns": ev.get("num_turns"),
           "input_tokens": usage.get("input_tokens"), "output_tokens": usage.get("output_tokens"),
           "cache_read_tokens": usage.get("cache_read_input_tokens"), "cache_write_tokens": usage.get("cache_creation_input_tokens"),
           "usd": ev.get("total_cost_usd")}
    out = {k: v for k, v in out.items() if isinstance(v, (int, float)) and not isinstance(v, bool)}
    return out or None


# ---------------------------------------------------------------------------------------------- run
def run(routine: Routine, kickoff: str, *, clients, mcp_url: str, model: str | None = None, driver: Driver | None = None,
        on_call: OnCall | None = None, on_result: OnResult | None = None, on_text: OnText | None = None,
        stop: threading.Event | None = None) -> RunResult:
    """Run one routine once. Returns when the run has ended and its process group is gone. A driver that raises has its
    exception re-raised after the token is revoked."""
    driver = driver or ClaudeCode()
    problem = driver.available()
    if problem:
        return RunResult(routine.id, "failed", error=problem)
    stop = stop or threading.Event()
    if stop.is_set():  # stopped before it started (a shutdown, a switch turned off): nothing is launched
        return RunResult(routine.id, "stopped")
    calls: list[dict] = []

    def _call(tool: str, args: dict) -> None:
        calls.append({"tool": tool, "args": args})
        if on_call:
            on_call(tool, args)

    def _result(tool: str, ok: bool, err: str | None = None, ids: dict | None = None) -> None:
        for c in reversed(calls):
            if c["tool"] == tool and "ok" not in c:
                c["ok"] = ok
                if err:
                    c["error"] = err
                if ids:
                    c["returned"] = ids
                break
        if on_result:
            on_result(tool, ok, err, ids or {})

    token = clients.mint(routine.client_id, routine.name, tools=routine.tools)  # memoryd serves this token only these
    try:
        out = driver.run(Session(routine, kickoff, token, model or routine.model, mcp_url, stop, _call, _result,
                                 on_text or (lambda text: None)))
    finally:
        clients.revoke(routine.client_id)  # the run's token dies with the run, however it ended
    ended = "stopped" if stop.is_set() and out.ended != "timed_out" else out.ended
    if ended not in ENDED:
        raise ValueError(f"driver {driver.name} reported {out.ended!r}; a run ends {', '.join(ENDED)}")
    return RunResult(routine.id, ended, out.text, calls, out.cost, out.error)


def allowed_tools(routine: Routine) -> list[str]:
    return [f"mcp__{SERVER}__{t}" for t in routine.tools]


def command(binary: str, session: Session, config: Path, system_file: Path) -> list[str]:
    """Claude Code's command line for one run: flags and paths only. The kickoff goes in on standard input and the system
    prompt in `system_file`, so no memory-derived text is on a command line. Every isolation flag stays: no built-in
    tools (`--tools ""`), only the MCP server in `config` (`--strict-mcp-config`), no slash commands, no settings files,
    no session saved, anything not allowed denied."""
    return [binary, "-p", "--system-prompt-file", str(system_file), "--model", session.model,
            "--tools", "", "--mcp-config", str(config), "--strict-mcp-config",
            "--allowedTools", ",".join(allowed_tools(session.routine)),
            "--permission-mode", "dontAsk", "--setting-sources", "", "--no-session-persistence", "--disable-slash-commands",
            "--output-format", "stream-json", "--verbose"]


def private_file(folder: Path, name: str, text: str) -> Path:
    """A file in the run's private folder that only this account can read, created fresh (never an existing one)."""
    path = folder / name
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)
    return path


def private_dir() -> Path:
    """A temp folder only this account can read (mkdtemp makes it 0700), named so a later start can tell whose it was."""
    return Path(tempfile.mkdtemp(prefix=f"{TEMP_PREFIX}{os.getpid()}-"))


def sweep_stale_dirs() -> int:
    """Remove temp folders left by a memoryd that was killed mid-run (their tokens were revoked when memoryd started
    again; this takes the files too). A folder whose memoryd is still alive is left alone."""
    n = 0
    for p in Path(tempfile.gettempdir()).glob(f"{TEMP_PREFIX}*"):
        m = re.match(rf"{TEMP_PREFIX}(\d+)-", p.name)
        if not m or not p.is_dir() or int(m.group(1)) == os.getpid():
            continue
        try:
            os.kill(int(m.group(1)), 0)
            continue  # that memoryd is running
        except ProcessLookupError:
            pass
        except PermissionError:
            continue
        shutil.rmtree(p, ignore_errors=True)
        n += 1
    return n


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


class ClaudeCode:
    """The process driver: one headless Claude Code per run, connected only to memoryd's MCP endpoint."""

    name = "claude-code"

    def __init__(self, binary: str | None = None, grace_s: float | None = None):
        self.binary = binary or claude_binary()
        self.grace_s = grace_s

    def available(self) -> str | None:
        return None if Path(self.binary).exists() or shutil.which(self.binary) else "Claude Code is not installed (the `claude` command)."

    def run(self, s: Session) -> Outcome:
        tmp = private_dir()
        proc = None
        try:
            cfg = private_file(tmp, "mcp.json", json.dumps({"mcpServers": {SERVER: {
                "type": "http", "url": s.mcp_url, "headers": {"Authorization": f"Bearer {s.token}"}}}}))
            system = private_file(tmp, "system.md", s.routine.prompt)
            kickoff = private_file(tmp, "kickoff.md", s.kickoff)
            proc = Process(command(self.binary, s, cfg, system), cwd=tmp, env=child_env(), stdin=kickoff,
                           **({"grace_s": self.grace_s} if self.grace_s is not None else {}))
            return self._follow(proc, s)
        finally:
            if proc is not None:
                proc.end()
            shutil.rmtree(tmp, ignore_errors=True)

    def _follow(self, proc: Process, s: Session) -> Outcome:
        deadline = time.monotonic() + s.routine.timeout_s
        pending: dict[str, str] = {}
        result: dict = {}
        while True:  # stdout until it closes; the clock and the stop switch are checked at least every 0.1 s
            if s.stop.is_set():
                return Outcome("stopped", result.get("result"), cost=cost_of(result))
            left = deadline - time.monotonic()
            if left <= 0:
                return Outcome("timed_out", result.get("result"), f"The run passed its {s.routine.timeout_s} s limit.", cost_of(result))
            line = proc.next_line(min(0.1, left))
            if line is EOF:
                break
            if line is None:
                continue
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            if not isinstance(ev, dict):
                continue
            msg = ev.get("message")
            for block in (msg.get("content") or []) if isinstance(msg, dict) and isinstance(msg.get("content"), list) else []:
                if not isinstance(block, dict):
                    continue
                if block.get("type") == "tool_use":
                    tool = str(block.get("name", "")).removeprefix(f"mcp__{SERVER}__")
                    pending[block.get("id")] = tool
                    s.on_call(tool, block.get("input") if isinstance(block.get("input"), dict) else {})
                elif block.get("type") == "tool_result" and block.get("tool_use_id") in pending:
                    ok, err, ids = _result_ok(block.get("content"))
                    s.on_result(pending.pop(block["tool_use_id"]), ok and not block.get("is_error"), err, ids)
                elif block.get("type") == "text" and ev.get("type") == "assistant" and isinstance(block.get("text"), str):
                    s.on_text(block["text"])
            if ev.get("type") == "result":
                result = ev
        while not proc.exited():  # stdout closed: wait for the exit, still on the clock
            if s.stop.is_set():
                return Outcome("stopped", result.get("result"), cost=cost_of(result))
            if time.monotonic() >= deadline:
                return Outcome("timed_out", result.get("result"), f"The run passed its {s.routine.timeout_s} s limit.", cost_of(result))
            time.sleep(0.05)
        text, cost = result.get("result"), cost_of(result)
        if proc.returncode == 0 and not result.get("is_error"):
            return Outcome("finished", text, cost=cost)
        why = proc.stderr_tail().strip() or (", ".join(result.get("errors") or []) if isinstance(result.get("errors"), list) else "") \
            or str(result.get("subtype") or "") or f"exit code {proc.returncode}"
        return Outcome("failed", text, why[-800:], cost)


# ---------------------------------------------------------------------------------------------- ask
ASK_TIMEOUT_S = 300


def receipt_body(receipt: dict | None, model: str) -> dict:
    """The receipt ask writes, from what the caller says is sent. Refuses (ValueError) unless it names who sends it
    (tool, client_id), the references and sizes released ([{ref, ts?, chars}], empty only when nothing cites memory),
    and what the content was derived from with its total size (derived_from.chars)."""
    if not isinstance(receipt, dict):
        raise ValueError("ask sends text to a model: pass the receipt (what is sent: source, references and sizes)")
    for k in ("tool", "client_id"):
        if not isinstance(receipt.get(k), str) or not receipt[k]:
            raise ValueError(f"ask's receipt needs {k}")
    released = receipt.get("released")
    if not isinstance(released, list) or not all(
            isinstance(x, dict) and isinstance(x.get("ref"), str) and isinstance(x.get("chars"), int) for x in released):
        raise ValueError("ask's receipt needs released: the references sent, each with its size in characters")
    derived = receipt.get("derived_from")
    if not isinstance(derived, dict) or not derived or not isinstance(derived.get("chars"), int):
        raise ValueError("ask's receipt needs derived_from: what the text was made from, with its size (chars)")
    if "text" in receipt or any(isinstance(x, dict) and "text" in x for x in released):
        raise ValueError("a receipt lists references and sizes, never the text")
    return {"decision": "allow", **receipt, "model": model, "sent_to_model": True}


def ask(system: str, user: str, *, schema: dict, model: str, receipt: dict | None, receipts,
        driver: Callable[[str, str, dict, str], dict] | None = None) -> dict:
    """One structured question, no tools. The receipt is written before the model starts (once it starts, the content
    has left); without a receipt, or without a receipt log to write it to, nothing is sent."""
    body = receipt_body(receipt, model)
    if receipts is None:
        raise ValueError("ask needs the receipt log: nothing is sent to a model without a receipt")
    receipts.append(body)
    return (driver or ClaudeAsk())(system, user, schema, model)


class ClaudeAsk:
    """The process driver for ask: Claude Code with no tools and no MCP server, one JSON answer matching the schema.
    The same process handling as a run: its own group, a wall-clock timeout, stderr drained, its temp folder removed."""

    name = "claude-code"

    def __init__(self, binary: str | None = None, timeout_s: int = ASK_TIMEOUT_S, grace_s: float | None = None):
        self.binary, self.timeout_s, self.grace_s = binary or claude_binary(), timeout_s, grace_s

    def command(self, system_file: Path, schema: dict, model: str) -> list[str]:
        """Flags and paths only: the user text goes in on standard input and the system prompt in `system_file`. The
        schema is the answer's shape, not content, so it stays an argument."""
        return [self.binary, "-p", "--system-prompt-file", str(system_file), "--model", model, "--tools", "",
                "--strict-mcp-config", "--setting-sources", "", "--no-session-persistence", "--disable-slash-commands",
                "--output-format", "json", "--json-schema", json.dumps(schema)]

    def __call__(self, system: str, user: str, schema: dict, model: str) -> dict:
        tmp = private_dir()
        proc = None
        try:
            system_file, user_file = private_file(tmp, "system.md", system), private_file(tmp, "user.md", user)
            proc = Process(self.command(system_file, schema, model), cwd=tmp, env=child_env(), stdin=user_file,
                           **({"grace_s": self.grace_s} if self.grace_s is not None else {}))
            deadline = time.monotonic() + self.timeout_s
            lines = []
            while True:
                left = deadline - time.monotonic()
                if left <= 0:
                    raise RuntimeError(f"Claude Code did not answer within {self.timeout_s} s.")
                line = proc.next_line(min(0.1, left))
                if line is EOF:
                    break
                if line is not None:
                    lines.append(line)
            while not proc.exited():
                if time.monotonic() >= deadline:
                    raise RuntimeError(f"Claude Code did not answer within {self.timeout_s} s.")
                time.sleep(0.05)
            stdout = "".join(lines)
            if proc.returncode != 0:
                raise RuntimeError(f"Claude Code failed: {(proc.stderr_tail() or stdout)[-300:]}")
        finally:
            if proc is not None:
                proc.end()
            shutil.rmtree(tmp, ignore_errors=True)
        body = json.loads(stdout)
        out = body.get("structured_output")
        if out is None:
            text = body.get("result") or ""
            m = re.search(r"\{.*\}", text, re.S)
            out = json.loads(m.group(0)) if m else None
        if not isinstance(out, dict):
            raise RuntimeError("Claude did not return a draft.")
        return out
