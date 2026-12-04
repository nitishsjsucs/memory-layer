"""Learned skill drafts, on disk under <home>/skills/. Never in an agent's folder: only the owner's Install puts one there.

Two files, both private and written whole (files.write_json):

  learned.json        what the learner saved and the owner has not dismissed, and the names the owner dismissed. A
                      draft holds text a model wrote from memory, its verified quotes and where they are
                      ({timestamp, app, source, ref, quote}), the three scenarios it checked, and, once installed, where.
                      It holds memory-derived content, so it is a registered store: Forget, a new exclusion and
                      retention delete every draft (and dismissed name) whose evidence came from a moment now gone.
  learner-state.json  the learner's own state, which holds no content: for each draft it wrote, a hash of what it last
                      wrote (an update is allowed only while the draft still matches it, so the owner's edit is never
                      overwritten), and content-free notes of what Forget, exclusions and retention removed.
"""

from __future__ import annotations

import hashlib
import json
import threading
import uuid
from pathlib import Path

from ..files import read_json, secure_dir, write_json

SCHEMA = 1
KEEP_REMOVALS = 20


def content_sha(d: dict) -> str:
    """What the learner owns of a draft: its name, description and instructions, as one hash."""
    raw = json.dumps([d.get("name"), d.get("description"), d.get("instructions")], ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def new_id() -> str:
    return f"ls-{uuid.uuid4().hex[:12]}"


class LearnedSkills:
    def __init__(self, directory: Path):
        self.dir = secure_dir(directory)
        self.path = self.dir / "learned.json"
        self.state_path = self.dir / "learner-state.json"
        self.lock = threading.RLock()

    # ---------------------------------------------------------------- files
    def _data(self) -> dict:
        d = read_json(self.path, None)
        if not isinstance(d, dict) or d.get("schemaVersion") != SCHEMA:
            d = {"schemaVersion": SCHEMA}
        d.setdefault("drafts", [])
        d.setdefault("dismissed", [])
        return d

    def _state(self) -> dict:
        s = read_json(self.state_path, None)
        if not isinstance(s, dict) or s.get("schemaVersion") != SCHEMA:
            s = {"schemaVersion": SCHEMA}
        s.setdefault("owned", {})
        s.setdefault("removals", [])
        return s

    def paths(self) -> list[Path]:
        return [p for p in (self.path, self.state_path) if p.exists()]

    # ---------------------------------------------------------------- reads
    def drafts(self) -> list[dict]:
        with self.lock:
            return self._data()["drafts"]

    def get(self, sid: str) -> dict | None:
        return next((d for d in self.drafts() if d.get("id") == sid), None)

    def by_name(self, name: str) -> dict | None:
        return next((d for d in self.drafts() if d.get("name") == name), None)

    def dismissed(self) -> list[dict]:
        with self.lock:
            return self._data()["dismissed"]

    def is_dismissed(self, name: str) -> bool:
        return any(x.get("name") == name for x in self.dismissed())

    def owned_sha(self, sid: str) -> str | None:
        with self.lock:
            return self._state()["owned"].get(sid)

    def owned(self, d: dict) -> bool:
        """The learner wrote this draft and nobody has changed it since."""
        sha = self.owned_sha(d.get("id", ""))
        return sha is not None and sha == content_sha(d)

    def removals(self) -> list[dict]:
        with self.lock:
            return self._state()["removals"]

    # ---------------------------------------------------------------- writes
    def put(self, draft: dict, *, by_learner: bool) -> dict:
        """Insert or replace a draft (by id). `by_learner`: record the hash of what the learner wrote."""
        with self.lock:
            data = self._data()
            data["drafts"] = [d for d in data["drafts"] if d.get("id") != draft["id"]] + [draft]
            write_json(self.path, data)
            if by_learner:
                s = self._state()
                s["owned"][draft["id"]] = content_sha(draft)
                write_json(self.state_path, s)
        return draft

    def dismiss(self, sid: str, at: str) -> dict:
        """The owner's no: the draft goes, and its name is never saved again (until Forget takes its evidence)."""
        with self.lock:
            data = self._data()
            d = next((x for x in data["drafts"] if x.get("id") == sid), None)
            if d is None:
                raise KeyError(sid)
            data["drafts"] = [x for x in data["drafts"] if x.get("id") != sid]
            if not any(x.get("name") == d["name"] for x in data["dismissed"]):
                data["dismissed"].append({"name": d["name"], "at": at,
                                          "refs": [e["ref"] for e in d.get("evidence") or [] if e.get("ref")]})
            write_json(self.path, data)
            self._drop_owned({sid})
        return d

    def _drop_owned(self, ids: set[str]) -> None:
        s = self._state()
        if ids & s["owned"].keys():
            s["owned"] = {k: v for k, v in s["owned"].items() if k not in ids}
            write_json(self.state_path, s)

    def remove_where(self, gone, *, reason: str, at: str) -> dict:
        """Delete every draft and dismissed name whose evidence `gone(item)` says is gone. Returns counts, no content."""
        with self.lock:
            data = self._data()
            keep, dropped = [], []
            for d in data["drafts"]:
                (dropped if any(gone(e) for e in d.get("evidence") or []) else keep).append(d)
            names = [x for x in data["dismissed"] if not any(gone({"ref": r}) for r in x.get("refs") or [])]
            n_names = len(data["dismissed"]) - len(names)
            if not dropped and not n_names:
                return {}
            data["drafts"], data["dismissed"] = keep, names
            write_json(self.path, data)
            s = self._state()
            s["owned"] = {k: v for k, v in s["owned"].items() if k not in {d["id"] for d in dropped}}
            if dropped:
                s["removals"] = [*s["removals"], {"at": at, "reason": reason, "count": len(dropped)}][-KEEP_REMOVALS:]
            write_json(self.state_path, s)
        out = {"learned_drafts_deleted": len(dropped)} if dropped else {}
        if n_names:
            out["dismissed_names_dropped"] = n_names
        return out

    def clear(self) -> None:
        """The sandbox's fresh start for the guided demo."""
        with self.lock:
            for p in (self.path, self.state_path):
                p.unlink(missing_ok=True)
