"""Wires the pieces together: policy (hot-reloaded), agent registry, index, ledger, capture client, ingestor, gate, sampler."""

from __future__ import annotations

import logging
import subprocess
import sys
import threading
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from .capture import CaptureClient, CaptureControl, CaptureError
from .clients import ClientRegistry
from .db import iso
from .events import EventBus
from .files import private_umask, secure_tree
from .gate import Gate
from .index import MemoryIndex
from .ingest import IngestReport, Ingestor
from .ledger import Ledger
from .policy import Policy, PolicyError, PolicyLocked, load_policy
from .retrieval import CapturePostFilter, IndexRetriever
from .sampler import Sampler
from .stores import StoreRegistry


log = logging.getLogger("memoryd")


class PolicySource:
    """The policy file as the running memoryd sees it: re-read whenever it changes, and never a reason to fail a request.

    Calling it returns the policy in force. While the file is missing, unreadable or invalid, memoryd is *locked* and a
    call raises PolicyLocked instead: the gate refuses every agent (reason policy_invalid, with a receipt), an ingest pass
    stores nothing, and Memory Layer's own agents do not start. The owner's console keeps working; /v1/status says why.
    The next valid read ends the locked state by itself.

    Request handlers, the ingest loop, the schedule loop and the watcher call it at once. The file is stat()ed on every
    call (cheap) and read only when its signature changed, under one lock, so every caller sees one consistent state, and
    each change of state is noticed by exactly one caller: `on_change(state)` then runs once, outside the lock.
    """

    def __init__(self, path: Path, clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
                 on_change: Callable[[dict], None] | None = None):
        self.path = Path(path)
        self.clock = clock
        self.on_change = on_change
        self._lock = threading.Lock()
        self._sig: tuple | None = ()  # the file's stat signature at the last read; () before the first
        self._policy: Policy | None = None  # in force; None while locked
        self._last: Policy | None = None  # the last valid policy (the one in force when not locked)
        self._error: str | None = None
        self._since: datetime | None = None
        self._told = False  # the first state seen is the one memoryd starts in, not a change: not announced
        # Runs once, under the lock, before the first valid policy is served (an index upgrade deferred by a locked
        # start: no agent call or ingest pass may see a valid policy before it has run).
        self.before_first_valid: Callable[[Policy], None] | None = None

    def _signature(self) -> tuple | None:
        try:
            st = self.path.stat()
        except OSError:
            return None
        # ctime moves on chmod (a file made unreadable), ino on an atomic replace, mtime and size on an edit.
        return (st.st_mtime_ns, st.st_ctime_ns, st.st_size, st.st_ino, st.st_mode)

    def refresh(self) -> bool:
        """Re-read the file if it changed. Returns whether the state (valid or not, the error, the version) changed."""
        sig = self._signature()
        notify = None
        with self._lock:
            if sig == self._sig:  # unchanged, or still missing
                return False
            before = self._key()
            try:
                policy = load_policy(self.path)
                if self._last is None and self.before_first_valid is not None:
                    self.before_first_valid(policy)
                    self.before_first_valid = None
                self._policy = self._last = policy
                self._error = self._since = None
            except PolicyError as e:
                self._fail(str(e))
            except Exception as e:  # noqa: BLE001 - never a reason to fail a request; the owner is told
                self._fail(f"the policy file could not be loaded ({type(e).__name__})")
            self._sig = sig
            if self._key() != before:
                notify = self._state()
        if notify is not None:
            self._announce(notify, was_valid=before[0])
        return notify is not None

    def _fail(self, error: str) -> None:
        if self._policy is not None or self._since is None:
            self._since = self.clock()
        self._policy, self._error = None, error

    def _key(self) -> tuple:
        return (self._policy is not None, self._error, self._last.sha256 if self._last else None)

    def _announce(self, state: dict, was_valid: bool) -> None:
        first, self._told = not self._told, True
        if first:  # the state memoryd starts in, not a change: whoever starts it says so (`memoryd serve` prints it)
            return
        if state["valid"] and was_valid:  # an edit of a valid file into another valid one: not news at warning level
            log.info("the policy file %s changed (version %s)", state["path"], state["version"])
        elif state["valid"]:
            log.warning("the policy file %s is valid again (version %s); agents are answered and ingest runs again",
                        state["path"], state["version"])
        else:
            log.warning("the policy file %s has an error: %s. Locked: nothing is shared with agents, nothing new is "
                        "stored, and Memory Layer's agents do not start until it is fixed", state["path"], state["error"])
        if self.on_change is not None:
            try:
                self.on_change(state)
            except Exception:  # noqa: BLE001 - a listener never changes the state
                log.exception("a policy change listener failed")

    def __call__(self) -> Policy:
        self.refresh()
        with self._lock:
            if self._policy is not None:
                return self._policy
            raise PolicyLocked(self._state(), self._last)

    @property
    def locked(self) -> bool:
        self.refresh()
        with self._lock:
            return self._policy is None

    def last_valid(self) -> Policy | None:
        """The policy in force, or while locked the last one that was (None when memoryd started locked). For owner views
        that describe what is stored; never for deciding what an agent gets."""
        self.refresh()
        with self._lock:
            return self._last

    def state(self) -> dict:
        self.refresh()
        with self._lock:
            return self._state()

    def _state(self) -> dict:
        """What /v1/status shows under `policy`. version and sha256 are the last valid policy's (null if none)."""
        last = self._last
        return {"valid": self._policy is not None, "path": str(self.path), "version": last.version if last else None,
                "sha256": last.sha256[:12] if last else None, "error": self._error,
                "since": iso(self._since)}


def policy_loader(path: Path, clock: Callable[[], datetime] | None = None, *, locked_ok: bool = False) -> PolicySource:
    """The running policy. Without `locked_ok` an invalid file fails here (one-shot commands that need the policy);
    `memoryd serve` passes it, and starts locked instead, so the console can say why."""
    source = PolicySource(path, clock or (lambda: datetime.now(timezone.utc)))
    source.refresh()
    if not locked_ok and source.locked:
        raise PolicyError(source.state()["error"])
    return source


def macos_notifier(clients: ClientRegistry, policy: Callable[[], Policy]) -> Callable[[dict], None]:
    """Out-of-band consent prompt: a macOS notification pointing the user at the console."""

    def notify(c: dict) -> None:
        name = clients.list().get(c["client_id"], {}).get("display_name", c["client_id"])
        purpose = policy().purposes.get(c["purpose"]) or c["purpose"]
        msg = f"{name} is asking for: {purpose}. Open Memory Layer to allow or deny."
        # The message is passed as an argument, never spliced into the script.
        subprocess.Popen(["osascript", "-e", "on run argv", "-e", 'display notification (item 1 of argv) with title "Memory Layer"', "-e", "end run", msg],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    return notify


def macos_banner(message: str) -> None:
    subprocess.Popen(["osascript", "-e", "on run argv", "-e", 'display notification (item 1 of argv) with title "Memory Layer"', "-e", "end run", message],
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


@dataclass
class Runtime:
    settings: object
    policy: Callable[[], Policy]
    clients: ClientRegistry
    index: MemoryIndex
    ledger: Ledger
    capture: CaptureClient
    ingestor: Ingestor
    gate: Gate
    sampler: Sampler
    clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc)
    _stop: threading.Event = field(default_factory=threading.Event)
    _ingest_lock: threading.Lock = field(default_factory=threading.Lock)
    _embed_lock: threading.Lock = field(default_factory=threading.Lock)  # one embedding loop at a time; never held by Forget
    last_ingest: dict | None = None
    capture_error: str | None = None
    capture_control_error: str | None = None
    recording: dict | None = None
    _control_lock: threading.Lock = field(default_factory=threading.Lock)
    catalog: object = None  # workflows.catalog.WorkflowCatalog
    agents: object = None  # workflows.agents.WorkflowAgents
    routines: object = None  # routines.Routines: Memory Layer's own agents, their switchboard, schedule and log
    drafts: object = None  # workflows.drafting.Drafts
    events: EventBus = field(default_factory=EventBus)  # change signals for the console; never content
    stores: StoreRegistry = field(default_factory=StoreRegistry)  # every store derived from memory, and how to forget it
    team: object = None  # team.TeamService: team spaces, the team library and what the owner shared
    skills: object = None  # skills.SkillLearning: learned skill drafts and the learner's tools
    automations: object = None  # automate.AutomationService: proposals, approved automations and their results
    assistant: object = None  # assistant.Assistant: the owner's assistant and its conversations
    _owner_words: list = field(default_factory=list)  # one Forget's owner_words, handed from the workflows store to forget()
    _locked_before: bool = False  # the policy file was invalid at the last change (see _policy_changed)

    def reconcile_capture(self) -> dict:
        """Make the capture service's recording match the pause switch.

        Paused: stop the screen and audio whenever anything is still recording (also after the capture service was
        restarted). Not paused: resume only what memoryd itself paused, never something the user stopped elsewhere.
        """
        control = CaptureControl(self.capture)
        with self._control_lock:
            want_paused = self.ledger.pause.is_paused(self.clock())
            try:
                rec = control.recording()
                if want_paused and (rec["screen"] or rec["audio"]):
                    control.pause()
                    self.ledger.pause.set_capture_paused(True)
                    rec = control.recording()
                elif not want_paused and self.ledger.pause.capture_paused():
                    control.resume()
                    self.ledger.pause.set_capture_paused(False)
                    rec = control.recording()
                self.capture_control_error = None
                self.recording = rec
            except CaptureError as e:
                self.capture_control_error = str(e)
                self.recording = None
            return {"recording": self.recording, "error": self.capture_control_error}

    def forget(self, start: datetime, end: datetime) -> dict:
        """Delete [start, end] from every store in `self.stores` and from the capture service's raw data.

        Stores run in registration order, each isolated: a failure is reported under `errors` and on the receipt, and
        the rest still run. So the index always runs and records the range as forgotten, and nothing from the range is
        ingested again even if another store or the capture service fails. The workflows store runs before it, because
        it reads the moments in the range to scrub what the agents' prose repeats from them. A running agent update is stopped first,
        because an agent may hold evidence from the range in its context; the update can be resumed.
        Always leaves one receipt (an owner action: range, counts and errors, no content). The answer also carries
        `owner_words` (workflows/catalog.py): where text the owner typed still holds a detail only the forgotten moments
        held. Forget never changes the owner's words, so it says where they are; that list is never on the receipt.
        """
        from .db import iso

        if start >= end:
            raise ValueError("from must be before to")
        errors: dict = {}
        try:
            if self.routines is not None:  # every running routine, the workflow cycle among them
                self.routines.stop_all()
            elif self.agents is not None and self.agents.running():
                self.agents.stop()
        except Exception as e:  # noqa: BLE001 - forgetting must go on
            errors["agents"] = f"{type(e).__name__}: {e}"[:300]
        with self._ingest_lock:
            self._owner_words = []  # filled by the workflows store (_forget_workflows); never on the receipt
            counts, store_errors = self.stores.forget_all(start, end)
            owner_words, self._owner_words = self._owner_words, []
            errors.update(store_errors)
            try:
                cap = CaptureControl(self.capture).delete_range(start, end)
                cap_summary = {k: v for k, v in cap.items() if isinstance(v, int) and v}
                cap_error = None
            except CaptureError as e:
                cap_summary, cap_error = None, str(e)
        idx = counts.pop("index", None) or {"moments": 0, "by_source": {}}
        wf = counts.pop("workflows", None)
        if wf:
            idx = {**idx, "workflow_citations": wf}
        deleted = {"index": idx, "capture": cap_summary, "capture_error": cap_error}
        if counts:
            deleted["stores"] = counts
        if errors:
            deleted["errors"] = errors
        rec = self.ledger.receipts.append({
            "ts": iso(self.clock()), "tool": "forget", "client_id": "owner", "decision": "allow", "reason": "owner_forget",
            "range": {"from": iso(start), "to": iso(end)}, "released": [], "deleted": deleted,
        })
        self.events.publish("forget")
        return {"from": iso(start), "to": iso(end), **deleted, "receipt_id": rec["seq"], "owner_words": owner_words}

    def _forget_workflows(self, start: datetime, end: datetime) -> dict | None:
        """The workflow side of Forget: citations and drafts, skill drafts and guides built from changed workflows, and
        the queries and closing notes in the routines' log (every routine's runs, the workflow cycle among them)."""
        wf = self.catalog.forget(start, end, self._retention_cutoff()) if self.catalog is not None else None
        if wf is not None:  # the owner's words are pointed out to the owner in Forget's answer, never written to the receipt
            self._owner_words = wf.pop("owner_words", None) or []
        return self._after_workflow_removal(wf, scrub_log=True)

    def _reconcile_workflows(self, reason: str) -> dict | None:
        """The index lost moments to a new exclusion or to retention: the catalog drops or flags what cited them (see
        workflows/catalog.py). An exclusion is treated like Forget: a running agent update is stopped first, because an
        agent may hold the excluded text in its context, and the agents' log (search queries, draft titles) is
        scrubbed. After expiry the log is scrubbed only when the catalog lost something: its searches may name it."""
        if self.catalog is None:
            return None
        if reason == "excluded" and self.agents is not None and self.agents.running():
            self.agents.stop()
        wf = self.catalog.reconcile_sources(reason, self._retention_cutoff())
        touched = any(v for k, v in (wf or {}).items() if k != "ids")
        return self._after_workflow_removal(wf, scrub_log=reason == "excluded" or touched)

    def _after_workflow_removal(self, wf: dict | None, scrub_log: bool) -> dict | None:
        if not wf:
            return None
        ids = wf.pop("ids", [])
        if ids and self.drafts is not None:  # a skill or guide may repeat a removed quote word for word
            wf["skill_drafts"] = self.drafts.drop(ids)
        if scrub_log and self.agents is not None and self.agents.forget():
            wf["agent_log"] = 1
        return wf if any(wf.values()) else None

    def _retention_cutoff(self) -> datetime | None:
        """Moments older than this have expired from the index (None when the policy keeps everything). While the policy
        file is invalid, the last valid policy's retention: Forget must keep working, and nothing expires meanwhile."""
        from datetime import timedelta

        pol = self.shown_policy()
        days = pol.ingest.retention_days if pol else None
        return self.clock() - timedelta(days=days) if days else None

    def shown_policy(self) -> Policy | None:
        """The policy in force, or while the file is invalid the last valid one (None if memoryd started locked). For the
        owner's views and Forget only; what an agent gets is always decided with the policy in force (`self.policy()`)."""
        last = getattr(self.policy, "last_valid", None)
        return last() if last is not None else self.policy()

    def policy_state(self) -> dict:
        """What /v1/status shows under `policy` (PolicySource.state)."""
        state = getattr(self.policy, "state", None)
        if state is not None:
            return state()
        pol = self.policy()
        return {"valid": True, "path": pol.path, "version": pol.version, "sha256": pol.sha256[:12], "error": None, "since": None}

    # ---------------------------------------------------------------- guided demo (sandbox only: memoryd dev)
    DEMO_AGENTS = {"cursor", "claude_desktop"}

    def _demo_tokens(self) -> dict:
        import json as _json

        path = self.settings.home / "run" / "dev-agent-tokens.json"
        return _json.loads(path.read_text()) if path.exists() else {}

    def demo_agent(self, agent: str, tool: str, args: dict) -> dict:
        """Make a sandbox agent call memoryd, through exactly the code the MCP tools run: any tool the agent's MCP server
        lists, every argument validated as the server validates it (ValueError otherwise), then decision, scope, receipt."""
        from .tools import dispatch, listed_for

        token = self._demo_tokens().get(agent, "ml_not-a-real-token")
        a = {k: v for k, v in (args or {}).items() if v is not None}
        try:
            out = dispatch(self.gate, token, tool, a, strict=True, listed=True)
        except KeyError:
            raise ValueError(f"tool must be one of: {', '.join(t.name for t in listed_for(self.gate, token))}") from None
        rid = out.get("receipt_id") if isinstance(out, dict) else None
        receipt = self.ledger.receipts.get(rid) if rid else self.ledger.receipts.read(1)[-1] if self.ledger.receipts.count() else None
        return {"agent": agent, "tool": tool, "args": a, "result": out, "receipt": receipt}

    WORKFLOW_RECORDING = Path(__file__).resolve().parent.parent / "fixtures" / "workflow_run" / "sample_week.json"
    WORKFLOW_DRAFTS = Path(__file__).resolve().parent.parent / "fixtures" / "workflow_run" / "drafts.json"

    def demo_replay_workflows(self, pace: float = 0.35) -> dict:
        """Sandbox only: replay the recorded agent run on the sample week. Recorded skill and SOP drafts stand in too."""
        from .workflows.agents import ReplayDriver, load_recording

        if not self.WORKFLOW_RECORDING.exists():
            raise ValueError("no recorded workflow run: record one with `memoryd workflows record`")
        if self.WORKFLOW_DRAFTS.exists():
            import json as _json

            self.drafts.recorded = _json.loads(self.WORKFLOW_DRAFTS.read_text(encoding="utf-8"))
        if self.agents.running():
            raise ValueError("the workflow agents are already running")
        self.catalog.reset()  # the recording starts from an empty catalog; its revisions assume it
        for f in ("skill-drafts.json", "guides.json"):
            (self.catalog.dir / f).unlink(missing_ok=True)
        driver = ReplayDriver(load_recording(self.WORKFLOW_RECORDING), self.gate, self.index, pace_s=pace)
        return self.agents.run_now("demo", driver=driver)

    def demo_record_workflows(self, model: str = "opus") -> dict:
        """Sandbox only: run the real agents (Claude Code) on the sample week from an empty catalog and record every
        tool call, so the guided demo can replay it without a model or network."""
        if self.agents.running():
            raise ValueError("the workflow agents are already running")
        self.catalog.reset()
        self.agents.set_settings(model=model)
        return self.agents.run_now("record", record=self.WORKFLOW_RECORDING)

    def demo_reset(self) -> dict:
        """Put the sandbox back to the start of the demo: the full sample day, an empty receipt log, nothing paused, and
        every store the guided demo writes to as it was when the sandbox first started (`_demo_reset_stores`)."""
        import httpx as _httpx

        try:
            health = self.capture._http.get("/health").json()
            if not health.get("fixture"):
                raise ValueError("reset only works against the sample capture service")
            self.capture._http.post("/fixture/reset").raise_for_status()
        except _httpx.HTTPError as e:
            raise ValueError(f"sample capture service unreachable: {e}") from e
        self._demo_reset_stores()
        with self._ingest_lock:
            with self.index.db.tx(immediate=True) as c:
                for t in ("chunk_vecs", "chunks", "merged_refs", "moments", "cursors", "meta"):
                    c.execute(f"DELETE FROM {t}")
            with self.ledger.db.tx(immediate=True) as c:
                for t in ("receipts", "consents", "state"):
                    c.execute(f"DELETE FROM {t}")
        if self.agents is not None:
            self.agents.clear()
        if self.catalog is not None:
            self.catalog.reset()
            for f in ("skill-drafts.json", "guides.json", "profile.json"):
                (self.catalog.dir / f).unlink(missing_ok=True)
        self.reconcile_capture()
        return self.ingest_now()

    def _demo_reset_stores(self) -> None:
        """The sandbox's fresh start for the stores the demo writes to besides the index, the ledger and the catalog:
        every running routine and answer is stopped; approved automations are deleted (their routines, clients and
        grants) and proposals dropped; learned skills and the sandbox's own install folder (`<home>/agent-home`) go;
        the assistant's conversations go and it is switched off; the routines' log is emptied; the team state, the
        sample teammates and the sample space folder are removed and built again from fixtures/team_sample.json, as on
        the sandbox's first start (before the ledger is emptied, so the log starts empty). Sandbox only: a real memoryd
        has no reset."""
        import shutil as _shutil

        if not getattr(self.settings, "demo", False):
            raise ValueError("reset only works in the sandbox (memoryd dev)")
        home = Path(self.settings.home)
        if self.assistant is not None:
            self.assistant.stop(wait=True)
        if self.routines is not None:
            self.routines.stop_all()
        auto = getattr(self, "automations", None)
        if auto is not None:
            for aid in auto.ids():
                auto.delete(aid)
            auto.proposals_path.unlink(missing_ok=True)
            auto._submitted.clear()
            auto._finder_run = None
        skills = getattr(self, "skills", None)
        if skills is not None:
            skills.store.clear()
            skills._runs.clear()
        _shutil.rmtree(home / "agent-home", ignore_errors=True)  # where Install writes in the sandbox (skill_home)
        if self.assistant is not None:
            self.assistant.delete_all()
            r = self.assistant.routine()
            if r is not None and self.routines is not None:  # the guided demo switches it on from its panel
                self.routines.configure(r.switch, on=False)
        if self.routines is not None:
            self.routines.log.reset()
        if self.team is not None:
            from .team.sandbox import ensure_team

            for d in (self.team.dir, home / "sandbox-team", home / "team-space"):
                _shutil.rmtree(d, ignore_errors=True)
            ensure_team(self)

    def demo_verify_tampered(self) -> dict:
        """Sandbox only: change one quote in a copy of a saved workflow and run memoryd's publish check on the copy, with
        the review agent's own access. Nothing is saved; the catalog is untouched."""
        import copy as _copy
        import re as _re

        from .workflows import workspace as _wsm
        from .workflows.evidence import EvidenceError, Resolver, normalize_workflow

        wfs = [w for w in self.catalog.workflows() if not w.get("archived")]
        w = next((x for x in wfs if "refund" in (x.get("title") or "").lower()), wfs[0] if wfs else None)
        if w is None:
            raise ValueError("no saved workflow yet: run the workflow agents first")
        payload = {k: w.get(k) for k in ("title", "description", "trigger", "outcome", "confidence", "variations", "openQuestions")}
        payload["stages"] = [{"name": st["name"], "description": st["description"],
                              "evidence": [{"timestamp": e["timestamp"], "app": e["app"]} for e in st.get("evidence") or []],
                              "procedure": [{k: p[k] for k in ("kind", "text", "quote", "timestamp", "app")} for p in st.get("procedure") or []]}
                             for st in w["stages"]]
        policy = self.gate.policy()
        res = self.gate.resolve("workflow_review", "workflow_mapping", policy)
        if res.grant is None:
            raise ValueError("the review agent has no access")
        lo, hi = self.gate.window(res.grant, None)

        def check(p: dict) -> str | None:
            try:
                _wsm.validate_publication(p, normalize_workflow(p, Resolver(self.index, res.grant, lo, hi, policy.ingest.exclude)))
                return None
            except (EvidenceError, _wsm.WorkspaceError) as e:
                return str(e)

        tampered = _copy.deepcopy(payload)
        changed = None
        for i, st in enumerate(tampered["stages"]):
            for p in st["procedure"]:
                m = _re.search(r"\$(\d+)\.(\d\d)", p["quote"])
                if m:  # an amount the agent "remembered" wrong
                    new = f"${int(m.group(1)) + 10}.{m.group(2)}"
                    changed = {"stage": i + 1, "from": p["quote"], "to": p["quote"].replace(m.group(0), new, 1)}
                    p["quote"] = changed["to"]
                    break
            if changed:
                break
        if changed is None:
            p = tampered["stages"][0]["procedure"][0]
            changed = {"stage": 1, "from": p["quote"], "to": p["quote"] + " (approved)"}
            p["quote"] = changed["to"]
        return {"workflow": w["title"], "original": check(payload), "changed": changed, "tampered": check(tampered)}

    def demo_tamper(self) -> dict:
        """Edit one receipt in a copy of the ledger (flip a refusal to an allow) and verify the copy."""
        import json as _json
        import shutil as _shutil
        import sqlite3 as _sqlite3
        import tempfile as _tempfile

        from .ledger import Ledger

        tmp = Path(_tempfile.mkdtemp(prefix="ml-tamper-"))
        try:
            src = _sqlite3.connect(self.settings.ledger_path)
            dst = _sqlite3.connect(tmp / "ledger.sqlite")
            src.backup(dst)
            src.close()
            row = dst.execute("SELECT seq, body, decision FROM receipts WHERE decision = 'deny' ORDER BY seq LIMIT 1").fetchone() \
                or dst.execute("SELECT seq, body, decision FROM receipts WHERE decision = 'pending' ORDER BY seq LIMIT 1").fetchone() \
                or dst.execute("SELECT seq, body, decision FROM receipts ORDER BY seq LIMIT 1").fetchone()
            if row is None:
                raise ValueError("no receipts yet")
            body = _json.loads(row[1])
            new_decision = "allow" if row[2] != "allow" else "deny"
            body["decision"] = new_decision
            dst.execute("UPDATE receipts SET body = ?, decision = ? WHERE seq = ?", (_json.dumps(body, sort_keys=True, separators=(",", ":")), new_decision, row[0]))
            dst.commit()
            dst.close()
            led = Ledger(tmp / "ledger.sqlite")
            v = led.receipts.verify()
            led.db.close()
        finally:
            _shutil.rmtree(tmp, ignore_errors=True)
        original = self.ledger.receipts.verify()
        return {"edited_seq": row[0], "edited": f"{row[2]} → {new_decision}", "copy": {"ok": v.ok, "first_bad_seq": v.first_bad_seq, "detail": v.detail},
                "original": {"ok": original.ok, "count": original.count}}

    def _control_loop(self, interval: float) -> None:
        while True:
            try:
                self.reconcile_capture()
            except Exception as e:  # keep serving; the console shows the error
                self.capture_control_error = f"capture control failed: {e}"
            if self._stop.wait(interval):
                return

    def ingest_now(self, embed_budget_s: float | None = None) -> dict:
        """One ingest pass under the ingest lock, then embedding outside it (so Forget never waits on the model).
        `embed_budget_s` bounds the embedding time; the background loop passes one, a one-off call embeds everything."""
        with self._ingest_lock:
            try:
                rep = self.ingestor.run_once(embed=False).to_dict()
            except PolicyLocked as e:  # nothing is fetched, purged or expired, and no cursor moves: caught up after the fix
                rep = {**IngestReport().to_dict(), "stopped": "policy_invalid", "why": e.state.get("error")}
                self.last_ingest = rep
                return rep
            for reason, n in (("excluded", rep.get("purged")), ("expired", rep.get("expired"))):
                if n:  # the index lost moments: what was derived from them is dropped or flagged
                    _, errors = self.stores.reconcile_all(reason)
                    rep["errors"] = [*rep["errors"], *(f"{k}: {v}" for k, v in errors.items())]
        rep["embedded"], err = self.embed_pending(embed_budget_s)
        if err:
            rep["errors"] = [*rep["errors"], err]
        if rep.get("added"):
            self.events.publish("ingest", added=rep["added"])
        self.last_ingest = rep
        self.capture_error = "; ".join(rep["errors"]) or None
        return rep

    def embed_pending(self, budget_s: float | None = None) -> tuple[int, str | None]:
        """Embed new chunks in small batches, each stored in its own short transaction (see MemoryIndex.embed_pending).
        Holds no lock Forget needs. Returns (how many, error or None)."""
        if self.ingestor.embedder is None or not self._embed_lock.acquire(blocking=False):
            return 0, None
        try:
            return self.index.embed_pending(self.ingestor.embedder, budget_s=budget_s, stop=self._stop.is_set), None
        except Exception as e:  # keyword search keeps working without vectors
            return 0, f"embeddings: {e}"
        finally:
            self._embed_lock.release()

    EMBED_BUDGET_S = 5.0  # per background pass, so a backlog delays the next ingest pass by seconds, not minutes

    def _ingest_loop(self, interval: float) -> None:
        while True:
            if self.index.scrub_pending:  # also while paused: a Forget must reach the bytes
                self.index.scrub()
            if not self.ledger.pause.is_paused(self.clock()):
                try:
                    self.ingest_now(self.EMBED_BUDGET_S)
                except Exception as e:  # keep serving; the console shows the error
                    self.capture_error = f"ingest failed: {e}"
            if self._stop.wait(interval):
                return

    POLICY_WATCH_S = 2.0  # how soon a change to the policy file is noticed when nothing else reads it

    def _policy_watch(self, interval: float) -> None:
        """Notice a broken or fixed policy file within seconds, so the console's banner appears and clears by itself."""
        while not self._stop.wait(interval):
            try:
                self.policy.refresh()
            except Exception:  # noqa: BLE001 - keep watching
                pass

    def _policy_changed(self, state: dict) -> None:
        """Once per change of the policy file's state (PolicySource.on_change): a content-free signal for the console.
        Entering the locked state stops what Memory Layer's own agents are running, as Forget stops them (a workflow
        cycle can be resumed); leaving it reloads their declarations against the fixed file's purposes."""
        self.events.publish("policy", valid=state["valid"])
        if self.routines is None:
            return
        if not state["valid"]:
            threading.Thread(target=self.routines.stop_all, name="policy-locked", daemon=True).start()
        elif self._locked_before:
            pol = self.shown_policy()
            if pol is not None:
                self.routines.reload(pol.purposes)
        self._locked_before = not state["valid"]

    def start_background(self) -> None:
        s = self.settings
        if hasattr(self.policy, "refresh"):
            threading.Thread(target=self._policy_watch, args=(self.POLICY_WATCH_S,), name="policy-watch", daemon=True).start()
        self.index.scrub_pending = True  # the first pass truncates any WAL a crash left behind
        if s.retrieval == "index" and s.ingest_interval > 0:
            threading.Thread(target=self._ingest_loop, args=(s.ingest_interval,), name="ingest", daemon=True).start()
        self.sampler.sample()
        threading.Thread(target=self.sampler.run, args=(5.0, self._stop), name="sampler", daemon=True).start()
        threading.Thread(target=self._control_loop, args=(5.0,), name="capture-control", daemon=True).start()
        if self.routines is not None:  # every scheduled routine, the workflow cycle among them
            threading.Thread(target=self.routines.schedule_loop, args=(self._stop,), name="routines-schedule", daemon=True).start()

    def stop(self) -> None:
        """Stop serving: every running routine is stopped, and this returns only once their processes are gone."""
        self._stop.set()
        if self.routines is not None:
            self.routines.shutdown()


def _upgrade_index(ingestor: Ingestor, policy: Policy) -> None:
    upgraded = ingestor.upgrade(policy)  # once, for an index written by an older memoryd
    if upgraded:
        done = "file rewritten" if upgraded["vacuumed"] else f"file not rewritten ({upgraded['error']}); retried next start"
        print(f"memoryd: upgraded the index ({upgraded['moments_masked']} moments masked, {upgraded['labels']} chunk labels "
              f"rebuilt, {done}) in {upgraded['seconds']} s", file=sys.stderr, flush=True)


def build_runtime(settings, *, clock: Callable[[], datetime] | None = None, capture: CaptureClient | None = None, notify: bool | None = None,
                  locked_ok: bool = False) -> Runtime:
    """Everything memoryd runs on. An invalid policy file raises PolicyError, unless `locked_ok` (memoryd serve): then
    memoryd starts locked (PolicySource) and the console says why."""
    clock = clock or (lambda: datetime.now(timezone.utc))
    private_umask()  # nothing created from here on is readable by other accounts
    secure_tree(settings.home, skip=("capture",))  # and old installs are fixed (the capture service's folder: 0700 only)
    policy = policy_loader(settings.policy_path, clock, locked_ok=locked_ok)
    clients = ClientRegistry(settings.clients_path)
    index = MemoryIndex(settings.index_path)
    ledger = Ledger(settings.ledger_path)
    capture = capture or CaptureClient(settings.capture_url, settings.capture_key)
    from .embed import load_embedder

    embedder = load_embedder(getattr(settings, "search", "keyword")) if settings.retrieval == "index" else None
    retriever = IndexRetriever(index, embedder) if settings.retrieval == "index" else CapturePostFilter(capture)
    want_notify = settings.notify if notify is None else notify
    gate = Gate(policy=policy, clients=clients, retriever=retriever, ledger=ledger, clock=clock,
                index=index if settings.retrieval == "index" else None,
                on_consent_request=macos_notifier(clients, policy) if want_notify and sys.platform == "darwin" else None)
    ingestor = Ingestor(capture, index, policy, clock=clock, backfill_hours=settings.backfill_hours, embedder=embedder)
    pol = policy.last_valid()
    if pol is not None:
        _upgrade_index(ingestor, pol)
    else:  # masking old rows needs the file's ingest rules: done under the source's lock before a valid policy is served
        policy.before_first_valid = lambda p: _upgrade_index(ingestor, p)
    rt = Runtime(settings, policy, clients, index, ledger, capture, ingestor, gate, Sampler.for_settings(settings.capture_url), clock)
    rt._locked_before = pol is None
    # Change signals for the console, from the ledger itself, so every writer is covered (the gate, Forget, drafts, the
    # Control API, the CLI) and the gate holds no runtime. Ids and decisions only, never content.
    ledger.receipts.on_append = lambda r: rt.events.publish("receipt", receipt_seq=r["seq"], client_id=r.get("client_id"),
                                                            tool=r.get("tool"), decision=r.get("decision"))
    ledger.consent.on_change = lambda c: rt.events.publish("consent", id=c["id"], status=c["status"])
    ledger.pause.on_change = lambda paused: rt.events.publish("pause", paused=paused)
    from .workflows.agents import WorkflowAgents
    from .workflows.catalog import WorkflowCatalog
    from .workflows.drafting import Drafts
    from .workflows.evidence import Sources

    def catalog_changed(cat: dict) -> None:
        """A signal only: the console re-reads the catalog through the Control API, where the owner view is rendered."""
        rt.events.publish("catalog", revision=cat.get("revision", 0))

    rt.catalog = gate.catalog = WorkflowCatalog(settings.home / "workflows", clock, sources=Sources(index), on_change=catalog_changed)
    rt.drafts = Drafts(settings.home / "workflows", clock, rt.catalog.profile, receipts=ledger.receipts)
    from .routines import Routines

    mcp_url = f"http://{settings.host}:{settings.port}/mcp"
    def purposes() -> dict | None:  # None while locked: declarations are checked against purposes once it is valid
        try:
            return policy().purposes
        except PolicyLocked:
            return None

    rt.routines = Routines(settings.home, clients=clients, purposes=purposes, mcp_url=mcp_url, clock=clock,
                           events=rt.events, paused=lambda: ledger.pause.is_paused(clock()), locked=lambda: policy.locked,
                           legacy_cycles={"workflows": settings.home / "workflows" / "last-run.json"})
    rt.agents = WorkflowAgents(rt, settings.home / "workflows", mcp_url,
                               notify=macos_banner if want_notify and sys.platform == "darwin" else None)
    # Registration order is the order Forget runs in. The workflows store goes before the index: it reads the moments
    # in the range (their text, window titles and URLs) to find what the agents' prose repeats, so it must see them
    # before they are deleted. Each store is isolated, so the index still always runs and records the range.
    wf_dir = settings.home / "workflows"
    rt.stores.register("workflows", holds="memory", forget=rt._forget_workflows, reconcile=rt._reconcile_workflows,
                       paths=lambda: sorted(p for p in wf_dir.glob("*") if p.is_file()))
    rt.stores.register("index", holds="memory", forget=index.delete_range,
                       paths=lambda: [p for p in (Path(f"{settings.index_path}{sfx}") for sfx in ("", "-wal", "-shm")) if p.exists()])
    from .team import TeamService

    rt.team = TeamService.for_runtime(rt)
    from .team.api import start_rule

    rt.routines.require(start_rule)  # the team agents start only from their own screens, bound to what the owner picked
    # Shared items and library copies: Forget withdraws every shared item whose source cited the range.
    rt.stores.register("team", holds="memory", forget=rt.team.forget_range, reconcile=rt.team.reconcile, paths=rt.team.store_paths)
    # The routines' log: labels may quote a search query or a draft title, notes are the model's words.
    rt.stores.register("routines", holds="memory", forget=rt.routines.forget_range, reconcile=rt.routines.reconcile,
                       paths=lambda: [p for p in (rt.routines.log.path,) if p.exists()])
    # Skill learning: learned skill drafts under <home>/skills/ and the learner's tools' service (memoryd/skills/).
    # Registered after the index: a draft whose evidence moment Forget, an exclusion or retention took is deleted.
    from .skills import SkillLearning

    rt.skills = gate.skills = SkillLearning.for_runtime(rt)
    rt.stores.register("skills", holds="memory", forget=rt.skills.forget_range, reconcile=rt.skills.reconcile,
                       paths=rt.skills.store_paths)

    # Automate my work: proposals, approved automations and their results (after the index: it checks what is gone).
    from .automate import AutomationService

    auto = AutomationService.for_runtime(rt, notify=macos_banner if want_notify and sys.platform == "darwin" else None)
    rt.stores.register("automations", holds="memory", forget=auto.forget_range, reconcile=auto.reconcile, paths=auto.store_paths)
    rt.catalog.owner_texts = auto.owner_texts  # an edited prompt is the owner's: Forget points out what it repeats
    consent_event = ledger.consent.on_change

    def consent_changed(c: dict) -> None:
        """The console hears of every consent change; an automation whose access the owner ended is switched off."""
        try:
            auto.access_ended(c)
        finally:
            consent_event(c)

    ledger.consent.on_change = consent_changed

    # The owner's assistant (memoryd/assistant/): its conversations hold answers and questions derived from memory.
    # After the index: a turn goes when a moment it read no longer resolves.
    from .assistant import Assistant

    rt.assistant = Assistant(rt)
    rt.stores.register("assistant", holds="memory", forget=rt.assistant.forget_range, reconcile=rt.assistant.reconcile,
                       paths=rt.assistant.paths)

    # Team learning: the suggestion agent's tools (tools/team_learning.py) reach the team library through the gate, and
    # the sandbox (memoryd dev) gets its invented teammates, once.
    gate.team = rt.team
    # Shared project context: the owner's project definitions are the owner's own words (no memory), kept beside the team
    # state; the project agent's drafts are part of the team store above.
    rt.stores.register("projects", holds="owner", paths=rt.team.projects.paths)
    if getattr(settings, "demo", False):
        from .team.sandbox import ensure_team

        ensure_team(rt)
    policy.on_change = rt._policy_changed  # from here on, each change of the file's state is announced once
    return rt
