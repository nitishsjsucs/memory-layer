"""The switchboard and the scheduler: which routines may run by themselves, when, and one model-using run at a time.

On and off. Whether a routine is on is the owner's choice, stored once, in <home>/routines/settings.json, under the
routine's switch: its id, or its group's name when it belongs to one (the four workflow agents are the group
`workflows`: they are switched, scheduled and modelled as one). "On" means it may run by itself, on its schedule. A
routine that is off runs only when the owner starts it (a button press). A routine that is off by default stays off
until the owner turns it on. Turning a switch off stops what is running under it and revokes its clients' tokens.

Tokens. Every run mints its client's token and revokes it when it ends (runner.run). At start, every routine's client
is revoked: a run memoryd did not see to its end (a hard kill) leaves no token that works.

One at a time. Every run that may use a model holds the one slot for its whole length (a group holds it for its whole
cycle). There is no persistent queue: once a minute the scheduler looks at the switched-on routines and groups that
are due, and starts the one that has waited longest (least recently started) if the slot is free; the others are
still due at the next look. An owner's start while the slot is taken is refused with the name of what is running,
rather than queued behind a 15-minute cycle unseen.

One check. Every start (the schedule, the general routes, a feature's own route or button) claims the slot, and every
switch-on goes through `configure`; both pass `check`, whatever the caller, so no route can get round a rule. Nothing
starts while memory is paused or the policy file is invalid (memoryd is locked). A feature declares its own rules with
`require(condition)`: a condition sees the routine, the action (start or switch_on), the trigger and `via`, the feature
that asked (None for the general routes and the schedule), and returns a StartRefused to refuse. Refusals are typed:
a code and a sentence for the owner.

State changes are published as `routine` events: {routine: id, state: running|finished|failed|timed_out|stopped|on|off}
(a group's cycle as {routine: <group>, state: <cycle state>}). Signals only; the console reads the details here.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable, Protocol

from ..db import iso
from ..files import read_json, secure_dir, write_json
from . import process, runner
from .declaration import MODELS, Loaded, Routine, RoutineError, default_roots, load, schedule_seconds
from .log import RoutineLog

RECENT = 5  # runs listed per routine in the list view


class StartRefused(ValueError):
    """The board will not start a routine, or switch it on, and why: `code` names the rule, the message is the owner's."""

    def __init__(self, code: str, message: str, status: int = 409):
        super().__init__(message)
        self.code, self.status = code, status


POLICY_INVALID = ("Your policy file has an error, so Memory Layer's agents do not start until it is fixed. Nothing was run.")
PAUSED = "Memory is paused, so Memory Layer's agents do not start. Resume memory first. Nothing was run."

# condition(routine, action, trigger, via) -> StartRefused, or None to let it pass. Must not take a feature's lock: the
# board may hold its own while it checks.
Condition = Callable[[Routine, str, str, "str | None"], "StartRefused | None"]


class GroupRunner(Protocol):
    """What runs a group (WorkflowAgents for `workflows`): it decides which member goes next and calls execute()."""

    def due(self) -> bool: ...

    def run_now(self, trigger: str = "manual", driver=None) -> dict: ...

    def running(self) -> bool: ...

    def stop(self) -> dict: ...


@dataclass
class _Active:
    routine: str
    stop: threading.Event
    run_id: str
    thread: threading.Thread | None = None


def _parse(ts: str | None) -> datetime | None:
    return datetime.fromisoformat(ts.replace("Z", "+00:00")) if ts else None


class Routines:
    def __init__(self, home: Path, *, clients, purposes: Callable[[], object], mcp_url: str, clock, events=None,
                 paused: Callable[[], bool] = lambda: False, locked: Callable[[], bool] = lambda: False,
                 loaded: Loaded | None = None,
                 legacy_cycles: dict[str, Path] | None = None, driver_factory: Callable[[], runner.Driver] | None = None):
        self.home = Path(home)
        self.dir = secure_dir(self.home / "routines")
        self.clients, self.mcp_url, self.clock, self.events, self.paused = clients, mcp_url, clock, events, paused
        self.locked = locked  # the policy file is invalid: nothing starts
        self.conditions: list[Condition] = []  # the features' own rules (require)
        self.driver_factory = driver_factory or runner.ClaudeCode
        loaded = loaded or load(default_roots(self.home), purposes=purposes())
        self.declared: dict[str, Routine] = loaded.routines
        self.refused: list[dict] = loaded.refused
        self.settings_path = self.dir / "settings.json"
        self.log = RoutineLog(self.dir, legacy_cycles)
        self.groups: dict[str, GroupRunner] = {}
        # Told of every run as it begins: hook(routine, record) may return a callable that gets the RunResult (or None)
        # once the run has ended and been logged, before the end is announced (automations keep their results this way).
        self.hooks: list[Callable[[Routine, dict], Callable[[runner.RunResult | None], None] | None]] = []
        self._lock = threading.RLock()
        self._slot: str | None = None  # the routine id or group holding the one model-using slot
        self._active: dict[str, _Active] = {}
        self._closed = False
        for r in self.declared.values():  # no run is active yet: a token a killed memoryd left behind dies now
            clients.revoke(r.client_id)
        self.log.close_interrupted(iso(clock()))
        runner.sweep_stale_dirs()

    # ---------------------------------------------------------------- declarations
    def get(self, rid: str) -> Routine:
        r = self.declared.get(rid)
        if r is None:
            raise KeyError(rid)
        return r

    def members(self, switch: str) -> list[Routine]:
        return [r for r in self.declared.values() if r.switch == switch]

    def reload(self, purposes) -> None:
        """Read every root again (the owner approved, changed or deleted a routine of their own). A routine that is no
        longer declared, or was refused this time, loses its token; a running one keeps running until it ends."""
        loaded = load(default_roots(self.home), purposes=purposes)
        with self._lock:
            gone = [r for rid, r in self.declared.items() if rid not in loaded.routines]
            self.declared, self.refused = loaded.routines, loaded.refused
        for r in gone:
            self.clients.revoke(r.client_id)

    def drop(self, rid: str) -> None:
        """Forget a routine of the owner's that was deleted: stop it, revoke its token, and drop its switch and its runs
        (their closing notes hold the model's words). Its file is the caller's to remove first."""
        r = self.declared.get(rid)
        if r is not None and r.origin != "owner":
            raise ValueError("only a routine of the owner's can be deleted")
        if rid in self._active:
            self.stop(rid)
        with self._lock:
            self.declared.pop(rid, None)
            s = self._settings()
            if rid in (s.get("switches") or {}):
                del s["switches"][rid]
                write_json(self.settings_path, s)
        if r is not None:
            self.clients.revoke(r.client_id)
        self.log.clear([rid])

    def add_group(self, name: str, group: GroupRunner) -> None:
        if not self.members(name):
            raise RoutineError(f"no routine declares group {name!r}")
        self.groups[name] = group

    # ---------------------------------------------------------------- the switchboard
    def _settings(self) -> dict:
        s = read_json(self.settings_path, {})
        return s if isinstance(s, dict) else {}

    def _switch(self, switch: str) -> dict:
        return (self._settings().get("switches") or {}).get(switch) or {}

    def _first(self, switch: str) -> Routine:
        m = self.members(switch)
        if not m:
            raise KeyError(switch)
        return m[0]

    def is_on(self, switch: str) -> bool:
        s = self._switch(switch)
        return bool(s["on"]) if "on" in s else self._first(switch).on_by_default

    def model_for(self, switch: str) -> str:
        return self._switch(switch).get("model") or self._first(switch).model

    def schedule_for(self, switch: str) -> str:
        return self._switch(switch).get("schedule") or self._first(switch).schedule

    def configure(self, switch: str, *, on: bool | None = None, model: str | None = None, schedule: str | None = None,
                  seed: bool = False, via: str | None = None) -> dict:
        """Store the owner's choices for a switch. `seed`: only fill what was never set (a migration). Switching on passes
        `check` (`via`: the feature that asked; None for the general route)."""
        self._first(switch)
        if on is True and not seed:
            self.check(switch, "switch_on", "owner", via)
        if model is not None and model not in MODELS:
            raise ValueError(f"model must be one of {sorted(MODELS)}")
        if schedule is not None:
            schedule_seconds(schedule)
        with self._lock:
            s = self._settings()
            s.setdefault("schemaVersion", 1)
            sw = s.setdefault("switches", {}).setdefault(switch, {})
            was_on = self.is_on(switch)
            for k, v in (("on", on), ("model", model), ("schedule", schedule)):
                if v is not None and not (seed and k in sw):
                    sw[k] = v
            if on is not None and not seed:
                sw["changed_at"] = iso(self.clock())
            write_json(self.settings_path, s)
        if on is False and not seed:
            self._switched_off(switch)
        if on is not None and not seed and on != was_on:
            self.publish(switch, "on" if on else "off")
        return dict(sw)

    def _switched_off(self, switch: str) -> None:
        """Off means off now: what runs under the switch is stopped and its clients lose their tokens."""
        group = self.groups.get(switch)
        if group is not None and group.running():
            group.stop()
        for r in self.members(switch):
            if r.id in self._active:
                self.stop(r.id)
            self.clients.revoke(r.client_id)

    # ---------------------------------------------------------------- the one check
    def require(self, condition: Condition) -> None:
        """A feature's own rule for starting or switching on its routines, checked on every path (see the module doc)."""
        self.conditions.append(condition)

    def check(self, holder: str, action: str, trigger: str = "manual", via: str | None = None) -> None:
        """The one place every start and every switch-on of a routine or a group passes. Raises StartRefused."""
        r = self.declared.get(holder) or self._first(holder)
        if action == "start":
            if self.locked():
                raise StartRefused("policy_invalid", POLICY_INVALID, 423)
            if self.paused():
                raise StartRefused("paused", PAUSED)
        for condition in list(self.conditions):
            refused = condition(r, action, trigger, via)
            if refused is not None:
                raise refused

    # ---------------------------------------------------------------- the one slot
    def claim(self, holder: str, trigger: str = "manual", via: str | None = None) -> None:
        """Take the model-using slot for a routine or a group (every start does, first passing `check`), or refuse:
        StartRefused for a rule, ValueError naming what holds the slot."""
        self.check(holder, "start", trigger, via)
        with self._lock:
            if self._closed:
                raise ValueError("memoryd is shutting down")
            if self._slot is not None and self._slot != holder:
                raise ValueError(f"{self._name(self._slot)} is running; start this when it has finished")
            self._slot = holder

    def release(self, holder: str) -> None:
        with self._lock:
            if self._slot == holder:
                self._slot = None

    def busy(self) -> str | None:
        return self._slot

    def _name(self, holder: str) -> str:
        r = self.declared.get(holder)
        return r.name if r else f"The {holder} routines"

    # ---------------------------------------------------------------- one run
    def execute(self, routine: Routine, kickoff: str, *, trigger: str, model: str | None = None, driver=None,
                on_call=None, on_result=None, on_text=None, stop: threading.Event | None = None,
                cycle: str | None = None) -> runner.RunResult:
        """Run a routine once, logged and announced: the record opens as running, each call adds its label (a refused
        call says so), and the record closes with how it ended, the closing note and the cost. The caller holds the slot."""
        from ..tools import describe_call

        stop = stop or threading.Event()
        if self._closed:  # memoryd is shutting down: the run is recorded as stopped and nothing is launched
            stop.set()
        driver = driver or self.driver_factory()
        model = model or self.model_for(routine.switch)
        rec = self.log.begin(routine.id, trigger=trigger, driver=driver.name, model=None if driver.name == "replay" else model,
                             started_at=iso(self.clock()), cycle=cycle)
        with self._lock:
            self._active[routine.id] = _Active(routine.id, stop, rec["id"], threading.current_thread())
        self.publish(routine.id, "running")
        after = []
        for hook in self.hooks:
            try:
                after.append(hook(routine, rec))
            except Exception:  # a hook never stops a run
                pass
        args_of: list[tuple[str, dict]] = []

        def _call(tool, args):
            args_of.append((tool, args))
            self.log.event(rec, iso(self.clock()), describe_call(tool, args), call=True)
            if on_call:
                on_call(tool, args)

        def _result(tool, ok, err, ids):
            if not ok:
                args = next((a for t, a in reversed(args_of) if t == tool), {})
                self.log.event(rec, iso(self.clock()), f"{describe_call(tool, args)} was refused", "error", err)
            if on_result:
                on_result(tool, ok, err, ids)

        ended, res = "failed", None
        try:
            res = runner.run(routine, kickoff, clients=self.clients, mcp_url=self.mcp_url, model=model, driver=driver,
                             on_call=_call, on_result=_result, on_text=on_text, stop=stop)
            ended = res.ended
            return res
        except Exception as e:
            res = runner.RunResult(routine.id, "failed", error=f"{type(e).__name__}: {e}"[:400])
            raise
        finally:
            with self._lock:
                self._active.pop(routine.id, None)
            self.log.finish(rec, ended, iso(self.clock()), text=res.text if res else None, cost=res.cost if res else None,
                            error=res.error if res else None)
            for done in after:
                try:
                    if done:
                        done(res)
                except Exception:  # a hook never changes how a run ended
                    pass
            self.publish(routine.id, ended)

    # ---------------------------------------------------------------- the owner's buttons
    def start(self, rid: str, trigger: str = "manual", *, kickoff: str | None = None, driver=None, via: str | None = None) -> dict:
        """Start a routine now (a grouped routine starts its group's cycle). Refused by `check` (typed), or while another
        run holds the slot. `via`: the feature asking, from its own route; None for the general route and the schedule."""
        r = self.get(rid)
        if r.group:
            group = self.groups.get(r.group)
            if group is None:
                raise ValueError(f"{r.name} runs only as part of its group, which is not available")
            group.run_now(trigger)
            return self.view(r)
        with self._lock:
            if rid in self._active:
                return self.view(r)
            self.claim(rid, trigger, via)
            stop = threading.Event()

            def go():
                try:
                    self.execute(r, kickoff or r.first_message(iso(self.clock())), trigger=trigger, driver=driver, stop=stop)
                except Exception:  # recorded as failed in the log; keep the scheduler serving
                    pass
                finally:
                    self.release(rid)

            t = threading.Thread(target=go, name=f"routine-{rid}", daemon=True)
            self._active[rid] = _Active(rid, stop, "", t)  # visible as running before the thread logs its record
            t.start()
        return self.view(r)

    def stop(self, rid: str, timeout: float = 15.0) -> dict:
        r = self.get(rid)
        group = self.groups.get(r.group) if r.group else None
        if group is not None and group.running():
            group.stop()
        with self._lock:
            a = self._active.get(rid)
        if a is not None:
            a.stop.set()
            if a.thread is not None and a.thread is not threading.current_thread():
                a.thread.join(timeout)
        return self.view(r)

    def wait(self, rid: str, timeout: float | None = None) -> dict:
        with self._lock:
            a = self._active.get(rid)
        if a is not None and a.thread is not None:
            a.thread.join(timeout)
        return self.view(self.get(rid))

    def running(self) -> list[str]:
        with self._lock:
            return list(self._active)

    def stop_all(self, timeout: float = 15.0) -> bool:
        """Stop every running routine and group, and return once their processes are gone (True) or the time is up."""
        for g in list(self.groups.values()):
            if g.running():
                g.stop()
        with self._lock:
            active = list(self._active.values())
        for a in active:
            a.stop.set()
        for a in active:
            if a.thread is not None and a.thread is not threading.current_thread():
                a.thread.join(timeout)
        return process.end_all() and not process.live()

    def shutdown(self, timeout: float = 15.0) -> bool:
        with self._lock:
            self._closed = True
        return self.stop_all(timeout)

    # ---------------------------------------------------------------- the schedule
    def _last_started(self, switch: str) -> datetime | None:
        group = self.groups.get(switch)
        if group is not None:
            c = self.log.cycle(switch) or {}
            return _parse(c.get("started_at"))
        last = self.log.last(switch)
        return _parse(last["started_at"]) if last else None

    def _due(self, switch: str) -> bool:
        if not self.is_on(switch):
            return False
        group = self.groups.get(switch)
        if group is not None:
            return group.due()
        if self._first(switch).group:  # a group with no runner never runs
            return False
        every = schedule_seconds(self.schedule_for(switch))
        if every is None or switch in self._active:
            return False
        last = self._last_started(switch)
        return last is None or self.clock() - last >= timedelta(seconds=every)

    def next_due(self, switch: str) -> str | None:
        if not self.is_on(switch) or switch in self.groups:
            return None
        every = schedule_seconds(self.schedule_for(switch))
        if every is None:
            return None
        last = self._last_started(switch)
        return iso(last + timedelta(seconds=every)) if last else iso(self.clock())

    def tick(self) -> str | None:
        """One look at the schedule: start the switched-on routine or group that is due and has waited longest, if
        memory is not paused and the slot is free. Returns what it started."""
        if self._closed or self.paused() or self.locked() or self._slot is not None:
            return None
        epoch = datetime.min.replace(tzinfo=self.clock().tzinfo)
        switches = list(dict.fromkeys(r.switch for r in self.declared.values()))
        due = [s for s in switches if self._due(s)]
        for s in sorted(due, key=lambda s: self._last_started(s) or epoch):
            try:
                if s in self.groups:
                    self.groups[s].run_now("schedule")
                else:
                    self.start(s, "schedule")
                return s
            except StartRefused:  # a rule says no to this one: look at the next
                continue
            except ValueError:  # the slot was taken in between: try at the next look
                return None
        return None

    def schedule_loop(self, stop: threading.Event, every_s: float = 60.0) -> None:
        while not stop.wait(every_s):
            try:
                self.tick()
            except Exception:  # keep serving
                pass

    # ---------------------------------------------------------------- Forget (the log is a registered store)
    def forget_range(self, start, end) -> int | None:
        """Forget reaches the log whatever the range: a label or a closing note does not say which moments it came from,
        so every record is scrubbed (Runtime.forget has already stopped what was running)."""
        return self.log.forget() or None

    def reconcile(self, reason: str) -> int | None:
        """A new exclusion is treated like Forget: a running routine may hold the excluded text in its context, so it is
        stopped, and the log is scrubbed. Expiry only ends how long verbatim memory is kept; the log is left as it is."""
        if reason != "excluded":
            return None
        self.stop_all()
        return self.log.forget() or None

    # ---------------------------------------------------------------- views
    def publish(self, routine: str, state: str) -> None:
        if self.events is not None:
            self.events.publish("routine", routine=routine, state=state)

    @staticmethod
    def run_summary(rec: dict | None) -> dict | None:
        if not rec:
            return None
        return {k: rec.get(k) for k in ("id", "trigger", "state", "started_at", "finished_at", "calls", "note", "cost",
                                        "error", "model", "driver", "cycle")}

    def view(self, r: Routine, *, full: bool = False) -> dict:
        """Everything the console's routines screen shows for one routine, so the list needs no second call."""
        runs = self.log.runs(r.id)
        with self._lock:
            active = r.id in self._active
            group = self.groups.get(r.group) if r.group else None
        out = {**r.declaration(), "switch": r.switch, "on": self.is_on(r.switch), "model": self.model_for(r.switch),
               "default_model": r.model, "schedule": self.schedule_for(r.switch), "default_schedule": r.schedule,
               "next_due": self.next_due(r.switch),
               "state": "running" if active else "idle", "group_running": bool(group and group.running()),
               "last_run": self.run_summary(runs[-1] if runs else None),
               "recent": [self.run_summary(x) for x in reversed(runs[-RECENT:])]}
        if full:
            out["prompt"] = r.prompt
            out["runs"] = list(reversed(runs))
        return out

    def status(self) -> dict:
        return {"routines": [self.view(r) for r in self.declared.values()], "refused": self.refused,
                "running": self._slot, "paused": bool(self.paused()), "locked": bool(self.locked()), "models": MODELS}
