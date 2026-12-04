"""`memoryd demo` (the advisor demo, end to end) and `memoryd dev` (a seeded backend for console work).

Both start the sample capture API and memoryd as separate processes on loopback and talk to memoryd the way
the real clients do: agents over MCP (Streamable HTTP), the user's decisions over the Control API.
"""

from __future__ import annotations

import asyncio
import json
import os
import secrets
import shutil
import signal
import socket
import sqlite3
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
from collections import deque
from datetime import datetime
from pathlib import Path

import httpx

from .clients import ClientRegistry
from .ledger import Ledger

BOLD, DIM, OK, NO, WARN, RESET = "\033[1m", "\033[2m", "\033[32m", "\033[31m", "\033[33m", "\033[0m"


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _port_busy(port: int) -> bool:
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", port)) == 0


def _wait(url: str, seconds: float = 20) -> None:
    deadline = time.time() + seconds
    while time.time() < deadline:
        try:
            if httpx.get(url, timeout=1).status_code == 200:
                return
        except httpx.HTTPError:
            pass
        time.sleep(0.15)
    raise RuntimeError(f"{url} did not come up")


async def _call(url: str, token: str, tool: str, args: dict) -> dict:
    from .bridge import call_tool

    return await call_tool(url, token, tool, args)


def _local(ts: str | None) -> str:
    return datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone().strftime("%H:%M") if ts else ""


def _show(title: str, who: str, purpose: str, query: str, out: dict) -> None:
    print(f"\n{BOLD}{title}{RESET}")
    print(f"  {DIM}agent{RESET} {who}   {DIM}purpose{RESET} {purpose}   {DIM}asks{RESET} \"{query}\"")
    d = out.get("decision")
    if d == "allow":
        via = f" · via consent until {_local(out['access']['expires_at'])}" if out.get("access") else ""
        print(f"  {OK}allowed{RESET} · {len(out['items'])} snippet(s){via} · receipt #{out['receipt_id']}")
        for it in out["items"]:
            meta = " · ".join(v for v in (_local(it.get("time")), it.get("app") or it.get("speaker")) if v)
            for i, line in enumerate(textwrap.wrap(it["text"], 92)):
                print(f"    {DIM}{meta if i == 0 else '':<22}{RESET} {line}")
        if out.get("note"):
            print(f"  {DIM}note:{RESET} {out['note']}")
    elif d == "consent_pending":
        print(f"  {WARN}consent pending{RESET} · request {out['consent_id']} · retry in {out['retry_after_s']} s · receipt #{out['receipt_id']}")
        print(f"  {DIM}{out.get('message', '')}{RESET}")
    else:
        print(f"  {NO}{d}{RESET} · {out.get('reason')} · receipt #{out.get('receipt_id')}")
        print(f"  {DIM}{out.get('message', '')}{RESET}")


class _Stack:
    """The sample capture API and memoryd, as subprocesses, plus helpers to drive them."""

    def __init__(self, home: Path, ml_port: int, retrieval: str = "index", ingest_interval: str = "10", log=subprocess.DEVNULL, demo: bool = False,
                 week: bool = False):
        self.home, self.ml_port, self.week = home, ml_port, week
        self.cap_port = _free_port()
        self.key = "cap_" + secrets.token_urlsafe(16)
        self.env = {**os.environ, "MEMORYLAYER_HOME": str(home), "MEMORYLAYER_PORT": str(ml_port),
                    "MEMORYLAYER_CAPTURE_URL": f"http://127.0.0.1:{self.cap_port}", "MEMORYLAYER_CAPTURE_KEY": self.key,
                    "MEMORYLAYER_RETRIEVAL": retrieval, "MEMORYLAYER_INGEST_INTERVAL": ingest_interval,
                    "MEMORYLAYER_NOTIFY": os.environ.get("MEMORYLAYER_NOTIFY", "0")}
        if demo:
            self.env["MEMORYLAYER_DEMO"] = "1"
        self.env.pop("MEMORYLAYER_POLICY", None)
        self.procs: list[subprocess.Popen] = []
        self.log = log
        self._err: deque[bytes] = deque(maxlen=200)  # the last lines memoryd wrote to stderr, for the error on exit
        self._drain: threading.Thread | None = None

    def start(self) -> None:
        capture = subprocess.Popen([sys.executable, "-m", "memoryd", "fixture-capture", "--port", str(self.cap_port),
                                    "--key", self.key] + (["--week"] if self.week else []), env=self.env,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        serve = subprocess.Popen([sys.executable, "-m", "memoryd", "serve", "--log-level", "warning"], env=self.env,
                                 stdout=self.log, stderr=subprocess.PIPE)
        self.procs = [capture, serve]
        # Read memoryd's stderr for as long as it runs. A pipe nobody reads fills up (64 KB), and memoryd then blocks in
        # its next log call while holding the logging lock, and with it whatever lock that thread held: the sandbox
        # stopped answering after a few dozen guided-demo resets that way. Only the tail is kept, for the exit message.
        self._drain = threading.Thread(target=_drain, args=(serve.stderr, self._err), name="memoryd-stderr",
                                       daemon=True)
        self._drain.start()
        _wait(f"http://127.0.0.1:{self.cap_port}/health")
        _wait(f"http://127.0.0.1:{self.ml_port}/health")
        self.console = (self.home / "run" / "console.token").read_text().strip()
        self.mcp_url = f"http://127.0.0.1:{self.ml_port}/mcp"

    def control(self, method: str, path: str, body: dict | None = None) -> dict:
        r = httpx.request(method, f"http://127.0.0.1:{self.ml_port}{path}", json=body,
                          headers={"Authorization": f"Bearer {self.console}"}, timeout=10)
        r.raise_for_status()
        return r.json()

    def call(self, token: str, tool: str, args: dict) -> dict:
        return asyncio.run(_call(self.mcp_url, token, tool, args))

    def stop(self) -> str:
        for p in self.procs:
            try:
                if os.getpgid(p.pid) == p.pid:  # started in its own session (the console: pnpm and vite)
                    os.killpg(p.pid, signal.SIGTERM)
                    continue
            except (ProcessLookupError, PermissionError):
                pass
            p.terminate()
        for p in self.procs:
            try:
                p.wait(timeout=5)
            except subprocess.TimeoutExpired:
                p.kill()
        if self._drain is not None:
            self._drain.join(timeout=2)  # the pipe closes when memoryd exits; the tail is complete after this
        if len(self.procs) > 1 and self.procs[1].returncode not in (0, -15, None):
            return b"".join(self._err).decode(errors="replace").strip()
        return ""


def _drain(stream, tail: deque) -> None:
    """Read a child's output to its end, keeping only the last lines in `tail`."""
    try:
        for line in iter(stream.readline, b""):
            tail.append(line)
    finally:
        stream.close()


def run_demo(keep: bool = False, retrieval: str = "index") -> int:
    home = Path(tempfile.mkdtemp(prefix="memorylayer-demo-"))
    reg = ClientRegistry(home / "clients.json")
    tokens = {"cursor": reg.mint("cursor", "Cursor"), "claude_desktop": reg.mint("claude_desktop", "Claude Desktop")}
    stack = _Stack(home, _free_port(), retrieval, ingest_interval="0")  # the demo runs ingest itself, step 0
    try:
        stack.start()
        search = stack.control("GET", "/v1/status").get("search", "")
        mode = (f"own index, scope compiled into SQL, {'hybrid keyword + semantic' if search == 'index_hybrid' else 'keyword'} search"
                if retrieval == "index" else "Phase 0 baseline: capture search + post-filter")
        print(f"{BOLD}Memory Layer · Phase 1 demo{RESET}  {DIM}({mode}; sample capture day; data folder {home}){RESET}")

        if retrieval == "index":
            rep = stack.control("POST", "/v1/ingest")
            masked = ", ".join(f"{k} {v}" for k, v in rep["masked"].items()) or "none"
            print(f"\n{BOLD}0. Ingest{RESET} {DIM}(capture service → memory.sqlite, one time cursor per content type){RESET}")
            emb = f" · {rep['embedded']} chunks embedded for semantic search" if rep.get("embedded") else ""
            print(f"  stored {rep['added']} moments · {rep['excluded']} never stored (excluded app: 1Password) · masked before storage: {masked}{emb}")

        q = "why did the webhook deploy fail? signature error"
        cd = "claude_desktop"
        _show("1. Cursor asks for coding help", "Cursor", "coding_help", q, stack.call(tokens["cursor"], "search_memory", {"query": q, "purpose": "coding_help", "time_range": "last_7d"}))
        a = {"query": "staging webhook secret env", "purpose": "coding_help", "limit": 2}
        _show("1b. Cursor asks where the webhook secret is set (the secret was masked " + ("before storage)" if retrieval == "index" else "on release)"), "Cursor", "coding_help", a["query"], stack.call(tokens["cursor"], "search_memory", a))

        if retrieval == "index":
            a = {"query": "my payment callback kept getting rejected", "purpose": "coding_help"}
            _show("1c. Cursor asks in different words (semantic search: no shared keywords)", "Cursor", "coding_help", a["query"],
                  stack.call(tokens["cursor"], "search_memory", a))

        out = stack.call(tokens[cd], "search_memory", {"query": q, "purpose": "coding_help", "time_range": "last_7d"})
        _show("2. Claude Desktop asks the same thing (no standing grant, but coding_help is requestable)", "Claude Desktop", "coding_help", q, out)
        cid = out.get("consent_id")
        if cid:
            card = stack.control("GET", "/v1/consent?status=pending")["consent"][0]
            print(f"\n{BOLD}3. The user sees a consent card in the menu bar{RESET}")
            print(f"  {card['agent_name']} asks for {card['purpose']} ({card['purpose_description']})")
            for line in card["scope"]:
                print(f"    · {line}")
            stack.control("POST", f"/v1/consent/{cid}/approve", {"duration": "once"})
            print(f"  {OK}approved once{RESET}")
            _show("3b. Claude Desktop retries: it gets the narrower scope it was approved for", "Claude Desktop", "coding_help", q,
                  stack.call(tokens[cd], "search_memory", {"query": q, "purpose": "coding_help", "time_range": "last_7d"}))
            out = stack.call(tokens[cd], "search_memory", {"query": "webhook secret", "purpose": "coding_help"})
            _show("3c. It asks again: the one-time approval is used up", "Claude Desktop", "coding_help", "webhook secret", out)
            if out.get("consent_id"):
                stack.control("POST", f"/v1/consent/{out['consent_id']}/deny")
                print(f"  {NO}the user denies{RESET}")
                _show("3d. It retries anyway", "Claude Desktop", "coding_help", "webhook secret",
                      stack.call(tokens[cd], "search_memory", {"query": "webhook secret", "purpose": "coding_help"}))

        a = {"query": "refunds runbook webhook staging secret", "purpose": "meeting_recap"}
        _show("4. Claude Desktop asks for what it does have: a meeting recap", "Claude Desktop", "meeting_recap", a["query"], stack.call(tokens[cd], "search_memory", a))
        _show("5. An unregistered agent tries", "unknown agent", "coding_help", q, stack.call("ml_not-a-real-token", "search_memory", {"query": q, "purpose": "coding_help"}))

        stack.control("POST", "/v1/pause", {"minutes": 15})
        _show("6. The user pauses Memory Layer from the menu bar; Cursor asks", "Cursor", "coding_help", q, stack.call(tokens["cursor"], "search_memory", {"query": q, "purpose": "coding_help"}))
        stack.control("POST", "/v1/resume")

        if retrieval == "index":
            lens = stack.control("POST", "/v1/lens", {"agent": "cursor", "purpose": "coding_help"})
            c = lens["counts"]
            why = ", ".join(f"{k.replace('_', ' ')} {v}" for k, v in sorted(c["hidden_by_reason"].items()))
            print(f"\n{BOLD}7. Lens: the user looks at the day as Cursor (dry run, no receipt){RESET}")
            print(f"  {c['visible']} moments visible, {c['hidden']} hidden ({why})")

        access = stack.call(tokens[cd], "my_access", {})
        print(f"\n{BOLD}8. Claude Desktop checks its access (my_access){RESET}")
        for x in access.get("access", []):
            print(f"  holds {x['purpose']} via {x['via']}: sources {x['sources']}, last {x['lookback_hours']} h, ≤{x['max_items']} snippets / {x['max_chars']} chars")
        for x in access.get("can_request", []):
            print(f"  can request {x['purpose']} ({x['description']})")

        from .cli import format_receipt

        ledger = Ledger(home / "ledger.sqlite")
        print(f"\n{BOLD}9. Receipts{RESET} {DIM}(references and counts only; the query is stored as a hash){RESET}")
        for r in ledger.receipts.read():
            print("  " + format_receipt(r))
        v = ledger.receipts.verify()
        print(f"  {OK if v.ok else NO}chain {'verified' if v.ok else 'BROKEN'}{RESET}: {v.count} receipts, head {v.head[:16]}…")
        ledger.db.close()

        tampered = home / "tampered.sqlite"
        src = sqlite3.connect(home / "ledger.sqlite")
        dst = sqlite3.connect(tampered)
        src.backup(dst)
        src.close()
        target = dst.execute("SELECT seq, body FROM receipts WHERE decision IN ('deny','pending') ORDER BY seq LIMIT 1").fetchone()
        body = json.loads(target[1])
        body["decision"] = "allow"
        dst.execute("UPDATE receipts SET body = ?, decision = 'allow' WHERE seq = ?", (json.dumps(body, sort_keys=True, separators=(",", ":")), target[0]))
        dst.commit()
        dst.close()
        tv = Ledger(tampered).receipts.verify()
        print(f"\n{BOLD}10. Someone edits receipt #{target[0]} to hide a refusal{RESET}")
        print(f"  {NO if not tv.ok else OK}verification {'fails' if not tv.ok else 'passes'}{RESET} at #{tv.first_bad_seq}: {tv.detail}")
        return 0 if v.ok and not tv.ok else 1
    finally:
        err = stack.stop()
        if err:
            print(f"\n{DIM}memoryd stderr:{RESET}\n{err[-2000:]}")
        if keep:
            print(f"\n{DIM}Kept {home}{RESET}")
        else:
            shutil.rmtree(home, ignore_errors=True)


def run_dev(home: str = "~/.memorylayer-dev", port: int = 7341, keep: bool = False, console: bool = False, open_browser: bool = False) -> int:
    """Seeded backend for console development. Never touches the real data folder.

    Starts from a clean index and receipt log each time (unless --keep), so the sample day is always today's.
    Registered agents are kept, so a real agent connected to the sandbox (e.g. Claude Code) keeps a working token;
    the two simulated agents get fresh tokens each start.
    """
    home_p = Path(home).expanduser()
    if home_p == Path("~/.memorylayer").expanduser():
        print("memoryd dev refuses to use your real data folder; pick another --home.", file=sys.stderr)
        return 2
    if _port_busy(port):
        print(f"Port {port} is already in use (is memoryd already running?).", file=sys.stderr)
        return 2
    home_p.mkdir(parents=True, exist_ok=True)
    if not keep:
        for name in ("memory.sqlite", "ledger.sqlite"):
            for f in home_p.glob(name + "*"):
                f.unlink()
    reg = ClientRegistry(home_p / "clients.json")
    tokens = {"cursor": reg.mint("cursor", "Cursor"), "claude_desktop": reg.mint("claude_desktop", "Claude Desktop")}
    tok_file = home_p / "run" / "dev-agent-tokens.json"
    tok_file.parent.mkdir(parents=True, exist_ok=True)
    tok_file.write_text(json.dumps(tokens, indent=2))
    tok_file.chmod(0o600)
    stack = _Stack(home_p, port, demo=True, week=True)
    stop = {"now": False}
    signal.signal(signal.SIGTERM, lambda *_: stop.update(now=True))
    try:
        stack.start()
        stack.control("POST", "/v1/ingest")  # the background loop may have run already; this makes sure
        moments = stack.control("GET", "/v1/status")["index"]["moments"]
        q = "why did the webhook deploy fail? signature error"
        stack.call(tokens["cursor"], "search_memory", {"query": q, "purpose": "coding_help", "time_range": "last_7d"})
        stack.call(tokens["cursor"], "search_memory", {"query": "staging webhook secret env", "purpose": "coding_help", "limit": 2})
        stack.call(tokens["claude_desktop"], "search_memory", {"query": "refunds runbook webhook", "purpose": "meeting_recap"})
        stack.call(tokens["claude_desktop"], "search_memory", {"query": q, "purpose": "coding_help"})  # leaves a pending consent
        stack.call("ml_not-a-real-token", "search_memory", {"query": q, "purpose": "coding_help"})
        print(f"memoryd dev: http://127.0.0.1:{port} (MCP /mcp, console API /v1) · sample capture on :{stack.cap_port} · data {home_p}")
        print(f"  {moments} moments indexed; seeded 5 agent requests and 1 pending consent request (ingest runs every 10 s)")
        print(f"  agent tokens for manual MCP tests: {tok_file}")
        console_proc = None
        if console:
            pnpm = shutil.which("pnpm")
            if not pnpm:
                print("  (pnpm not found: start the console yourself with `cd console && pnpm dev`)", file=sys.stderr)
            else:
                from .config import REPO_ROOT

                cenv = {**os.environ, "MEMORYLAYER_HOME": str(home_p), "MEMORYLAYER_PORT": str(port)}
                console_proc = subprocess.Popen([pnpm, "--dir", str(REPO_ROOT / "console"), "dev", "--port", "5173", "--strictPort"],
                                                env=cenv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
                stack.procs.append(console_proc)
                _wait("http://127.0.0.1:5173/", 60)
                url = "http://127.0.0.1:5173/?tour#/"
                print(f"  console: http://127.0.0.1:5173/#/   guided demo: {url}")
                if open_browser:
                    subprocess.Popen(["open", url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        else:
            print(f"  console: cd console && MEMORYLAYER_HOME={home_p} pnpm dev   (or: memoryd dev --console)")
        print("  Ctrl-C to stop.", flush=True)
        while not stop["now"]:
            time.sleep(0.5)
            if any(p.poll() is not None for p in stack.procs):
                print("A child process exited; stopping.", file=sys.stderr)
                return 1
    except KeyboardInterrupt:
        pass
    finally:
        err = stack.stop()
        if err:
            print(err[-2000:], file=sys.stderr)
    return 0
