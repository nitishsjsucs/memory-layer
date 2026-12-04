"""The routines' log: each routine's last runs, and the last cycle of each group, in one file under <home>/routines/.

A run's record keeps its state, start and end, how many tool calls it made, its activity labels, its closing note and
what it cost. Labels may quote a search query or a draft title (in curly quotes), and the closing note is the model's
own words, so the log holds memory-derived content: it is registered as a store, and Forget keeps every record's
shape but replaces each label with its content-free form from the tool registry and drops closing notes and details.
Forget scrubs every routine's whole log, not only runs inside the forgotten range: a label does not say which moments
it came from.

The workflow agents' old `workflows/last-run.json` is moved in as the `workflows` cycle the first time this log opens,
and the old file is deleted.

Records are plain dicts held in memory and written whole (files.write_json: private, crash-safe) on every change,
under one lock. A group's runner may keep a reference to its cycle record: Forget scrubs it in place.
"""

from __future__ import annotations

import threading
import uuid
from pathlib import Path

from ..files import read_json, secure_dir, write_json

KEEP_RUNS = 10  # per routine
KEEP_ACTIVITY = 200  # per run, and per cycle
NOTE_CHARS = 400
SCHEMA = 1


def scrub_entries(entries) -> bool:
    """Forget, for activity entries: drop details, keep each label's content-free form. True if anything changed."""
    from ..tools import scrub_label

    changed = False
    for e in entries:
        if not isinstance(e, dict):
            continue
        if e.pop("detail", None) is not None:
            changed = True
        label = e.get("label") or ""
        clean = scrub_label(label)
        if clean != label:
            e["label"] = clean
            changed = True
    return changed


class RoutineLog:
    def __init__(self, directory: Path, legacy_cycles: dict[str, Path] | None = None):
        self.dir = secure_dir(directory)
        self.path = self.dir / "runs.json"
        self.lock = threading.RLock()
        data = read_json(self.path, None)
        self.data = data if isinstance(data, dict) and data.get("schemaVersion") == SCHEMA else {"schemaVersion": SCHEMA}
        self.data.setdefault("routines", {})
        self.data.setdefault("cycles", {})
        for name, old in (legacy_cycles or {}).items():
            self._migrate(name, Path(old))

    def _migrate(self, name: str, old: Path) -> None:
        """Move a group's old ad hoc log in (unless this log already has that cycle), then delete the old file and any
        temp copy a crashed write left next to it."""
        leftovers = [old, *old.parent.glob(f".{old.name}.*.tmp")] if old.parent.is_dir() else []
        if not any(p.exists() for p in leftovers):
            return
        prior = read_json(old, None)
        with self.lock:
            if isinstance(prior, dict) and name not in self.data["cycles"]:
                self.data["cycles"][name] = prior
            self.save()
        for p in leftovers:
            p.unlink(missing_ok=True)

    def save(self) -> None:
        with self.lock:
            write_json(self.path, self.data)

    # ---------------------------------------------------------------- runs
    def begin(self, routine: str, *, trigger: str, driver: str, model: str | None, started_at: str, cycle: str | None = None) -> dict:
        rec = {"id": str(uuid.uuid4()), "routine": routine, "trigger": trigger, "state": "running", "started_at": started_at,
               "finished_at": None, "driver": driver, "model": model, "cycle": cycle, "calls": 0, "activity": [],
               "note": None, "cost": None, "error": None}
        with self.lock:
            runs = self.data["routines"].setdefault(routine, [])
            runs.append(rec)
            del runs[:-KEEP_RUNS]
            self.save()
        return rec

    def event(self, rec: dict, at: str, label: str, status: str = "running", detail: str | None = None, call: bool = False) -> None:
        item = {"at": at, "label": label, "status": status}
        if detail:
            item["detail"] = detail
        with self.lock:
            rec["activity"].append(item)
            del rec["activity"][:-KEEP_ACTIVITY]
            if call:
                rec["calls"] += 1
            self.save()

    def finish(self, rec: dict, ended: str, finished_at: str, *, text: str | None = None, cost: dict | None = None,
               error: str | None = None) -> None:
        with self.lock:
            rec.update(state=ended, finished_at=finished_at, note=(text or "").strip()[:NOTE_CHARS] or None, cost=cost,
                       error=(error or None) and error[:800])
            self.save()

    def runs(self, routine: str) -> list[dict]:
        with self.lock:
            return [dict(r, activity=list(r["activity"])) for r in self.data["routines"].get(routine, [])]

    def last(self, routine: str) -> dict | None:
        with self.lock:
            runs = self.data["routines"].get(routine) or []
            return dict(runs[-1], activity=list(runs[-1]["activity"])) if runs else None

    def close_interrupted(self, finished_at: str) -> int:
        """At start: a run still marked running was cut off when memoryd last stopped (a hard kill). Say so."""
        n = 0
        with self.lock:
            for runs in self.data["routines"].values():
                for r in runs:
                    if r.get("state") == "running":
                        r.update(state="stopped", finished_at=finished_at, error="memoryd stopped during this run")
                        n += 1
            if n:
                self.save()
        return n

    # ---------------------------------------------------------------- group cycles
    def cycle(self, name: str) -> dict | None:
        with self.lock:
            return self.data["cycles"].get(name)

    def set_cycle(self, name: str, record: dict | None) -> None:
        with self.lock:
            if record is None:
                self.data["cycles"].pop(name, None)
            else:
                self.data["cycles"][name] = record
            self.save()

    def clear(self, routines: list[str], cycle: str | None = None) -> None:
        """Drop the given routines' runs (and a group's cycle): the sandbox's reset."""
        with self.lock:
            for r in routines:
                self.data["routines"].pop(r, None)
            if cycle:
                self.data["cycles"].pop(cycle, None)
            self.save()

    def reset(self) -> None:
        """Drop every run and cycle: the sandbox's fresh start (Runtime.demo_reset)."""
        with self.lock:
            self.data["routines"].clear()
            self.data["cycles"].clear()
            self.save()

    # ---------------------------------------------------------------- Forget
    def forget(self) -> int:
        """Keep every record's shape; labels lose what they quoted, details and closing notes go. Returns how many runs
        and cycles changed (0: nothing held content)."""
        n = 0
        with self.lock:
            for runs in self.data["routines"].values():
                for r in runs:
                    changed = scrub_entries(r.get("activity") or [])
                    if r.get("note") is not None:
                        r["note"] = None
                        changed = True
                    n += changed
            for c in self.data["cycles"].values():
                if isinstance(c, dict):
                    n += scrub_entries([*(c.get("activity") or []), *([c["current"]] if c.get("current") else [])])
            if n:
                self.save()
        return n
