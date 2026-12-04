"""The project agent's drafts, and the run binding that keeps it on the one project the owner chose.

`<home>/team/drafts.json` (0600), part of the `team` store, holds:
  drafts  per draft: its project, a suggested state (done, in progress, next, blocked) and a few bullets, each with the
          citations memoryd checked ({timestamp, app, ref} of moments inside the project's scope), and what the owner
          edited (memory-derived: the model wrote the bullets from moments; the citations stay on this machine)
  runs    per project: when the owner last asked for a draft, how the run ended, and, in plain words with bullet numbers
          only, why memoryd dropped bullets (no content)

The promises, as they apply here:
- The model proposes, memoryd checks (`submit`). A bullet is kept only if every citation resolves, through the catalog's
  own citation check (workflows/evidence.py, `Resolver`), to a moment inside the project's scope that the agent could
  read (projects.ProjectResolver). Otherwise it is dropped and the agent is told why. One draft per run.
- The agent works only on the project the owner chose. `bind` ties the run's token to it for exactly the length of the
  run (in memory, never on disk); the tools refuse any other token.
- A draft is the owner's. Nothing is published from it without the owner's preview and Share (service.py takes a note
  with `draft` like any note, through the same confirm token); its citations never leave the machine, and a note
  published from a draft keeps them in the sharer's record (shared.json) so Forget can withdraw it.
- Forgettable. Forget of a range removes every bullet citing a moment in it (or one no longer in memory), a new
  exclusion and retention every bullet citing a moment the index no longer holds, and a draft left with no bullet goes.
"""

from __future__ import annotations

import threading
import uuid
from datetime import datetime
from pathlib import Path
from typing import Callable

from ..db import iso
from ..files import read_json, secure_dir, write_json
from .projection import STATUS_STATES

FORMAT = 1
MAX_BULLETS, MAX_CITES, BULLET_MAX, MAX_SUBMITS, KEEP_DRAFTS = 6, 5, 300, 3, 5
NO_RUN = ("There is no project to draft for: the owner starts this agent for one project from the Projects screen, and "
          "these tools work only during that run.")
CITE_HELP = "Cite {timestamp, app} exactly as project_moments returned them (its time and app)."


def _parse(ts) -> datetime | None:
    from .service import _parse as p

    return p(ts)


class Digest:
    """The draft store and the run binding. Writes hold the team state's lock (`team._writing`)."""

    def __init__(self, path: Path, team):
        self.path = Path(path)
        self.team = team
        self._bound: dict[str, str] = {}  # run token -> project id (in memory only)
        self._mem = threading.Lock()

    # ------------------------------------------------------------------ the file
    def _data(self) -> dict:
        d = read_json(self.path, None)
        if not isinstance(d, dict) or d.get("format") != FORMAT:
            d = {"format": FORMAT}
        for k in ("drafts", "runs"):
            if not isinstance(d.get(k), dict):
                d[k] = {}
        return d

    def _save(self, d: dict) -> None:
        secure_dir(self.path.parent)
        write_json(self.path, d)

    def _now(self) -> str:
        return iso(self.team.clock())

    def _changed(self) -> None:
        if self.team.events is not None:
            self.team.events.publish("team", space=None, change="drafts")

    def paths(self) -> list[Path]:
        return [self.path] if self.path.exists() else []

    # ------------------------------------------------------------------ the owner starts a run
    def begin(self, project_id: str) -> dict:
        """The owner asked for a draft for one project: open the run's record (the project must exist)."""
        p = self.team.projects.require(project_id)
        with self.team._writing():
            d = self._data()
            run = {"project_id": p["id"], "started_at": self._now(), "state": "starting", "finished_at": None, "error": None,
                   "draft_id": None, "dropped": [], "submissions": 0}
            d["runs"][p["id"]] = run
            self._save(d)
        self._changed()
        return dict(run)

    def bind(self, token: str, project_id: str) -> None:
        with self._mem:
            self._bound[token] = project_id
        self._set_run(project_id, state="running")

    def unbind(self, token: str, ended: str, error: str | None = None) -> None:
        with self._mem:
            pid = self._bound.pop(token, None)
        if pid is not None:
            self._set_run(pid, state=ended, finished_at=self._now(), error=error)

    def bound(self, token: str | None) -> str | None:
        with self._mem:
            return self._bound.get(token or "")

    def project_for(self, token: str | None) -> tuple[dict | None, str | None]:
        """The project the run may read, or (None, why not)."""
        pid = self.bound(token)
        if pid is None:
            return None, NO_RUN
        p = self.team.projects.get(pid)
        if p is None:
            return None, "The owner deleted this project, so there is nothing to draft."
        return p, None

    def _set_run(self, project_id: str, **fields) -> None:
        with self.team._writing():
            d = self._data()
            run = d["runs"].get(project_id)
            if run is None:
                return
            run.update(fields)
            self._save(d)
        self._changed()

    def run(self, project_id: str) -> dict | None:
        r = self._data()["runs"].get(project_id)
        return dict(r) if r else None

    # ------------------------------------------------------------------ the agent submits
    def submit(self, token: str | None, *, state, bullets, resolver, mask: Callable[[str], str]) -> tuple[dict | None, str, list[dict]]:
        """Check one draft. Returns (the draft kept, or None; what to tell the agent; the bullets dropped, each
        {bullet, reason} with its number only)."""
        p, why = self.project_for(token)
        if p is None:
            return None, why, []
        with self.team._writing():
            d = self._data()
            run = d["runs"].get(p["id"]) or {"dropped": [], "submissions": 0}
            if run.get("draft_id"):
                return None, "This run already submitted its draft, the one memoryd keeps. Stop.", []
            if run.get("submissions", 0) >= MAX_SUBMITS:
                return None, f"This run has submitted {MAX_SUBMITS} times. Stop.", []
            run["submissions"] = run.get("submissions", 0) + 1
            d["runs"][p["id"]] = run
            self._save(d)
            if state not in STATUS_STATES:
                return None, f"state is one of {', '.join(STATUS_STATES)}.", []
            if not isinstance(bullets, list) or not 1 <= len(bullets) <= MAX_BULLETS:
                return None, f"Submit 1 to {MAX_BULLETS} bullets, each {{text, cites}}.", []
            kept, dropped, texts = [], [], set()
            for n, b in enumerate(bullets, start=1):
                reason = None
                text = " ".join(str((b or {}).get("text") or "").split()) if isinstance(b, dict) else ""
                cites = (b or {}).get("cites") if isinstance(b, dict) else None
                if not text or len(text) > BULLET_MAX:
                    reason = f"A bullet is 1 to {BULLET_MAX} characters; this one has {len(text)}."
                elif text.casefold() in texts:
                    reason = "It repeats an earlier bullet."
                elif not isinstance(cites, list) or not 1 <= len(cites) <= MAX_CITES:
                    reason = f"A bullet cites 1 to {MAX_CITES} moments it is based on. {CITE_HELP}"
                else:
                    found = []
                    for i, c in enumerate(cites, start=1):
                        pt = resolver.point((c or {}).get("timestamp"), (c or {}).get("app")) if isinstance(c, dict) else None
                        if pt is None:
                            reason = (f"Its citation {i} does not name a moment inside this project that you could read. {CITE_HELP}")
                            break
                        e = pt.evidence()
                        if e["ref"] not in {x["ref"] for x in found}:
                            found.append({"timestamp": e["timestamp"], "app": e["app"], "ref": e["ref"]})
                if reason:
                    dropped.append({"bullet": n, "reason": reason})
                    continue
                texts.add(text.casefold())
                kept.append({"id": uuid.uuid4().hex[:8], "text": mask(text), "cites": found, "edited": False})
            run.setdefault("dropped", []).extend(dropped)
            if not kept:
                self._save(d)
                return None, "memoryd kept no bullet, so no draft was saved: " + " ".join(
                    f"Bullet {x['bullet']}: {x['reason']}" for x in dropped), dropped
            now = self._now()
            draft = {"id": uuid.uuid4().hex[:12], "project_id": p["id"], "project": p["name"], "type": "status", "state": state,
                     "bullets": kept, "created": now, "updated": now, "origin": "agent", "published": []}
            d["drafts"][draft["id"]] = draft
            run["draft_id"] = draft["id"]
            mine = _newest_first(x for x in d["drafts"].values() if x["project_id"] == p["id"])
            for old in mine[KEEP_DRAFTS:]:  # a few drafts per project; older ones the owner did not keep go
                d["drafts"].pop(old["id"], None)
            self._save(d)
        self._changed()
        said = f"Kept {len(kept)} of {len(bullets)} bullets as a draft for the owner to edit. Nothing is published until they press Share."
        if dropped:
            said += " Dropped: " + " ".join(f"Bullet {x['bullet']}: {x['reason']}" for x in dropped)
        return draft, said, dropped

    # ------------------------------------------------------------------ the owner's view and edits
    @staticmethod
    def view(dr: dict) -> dict:
        """A draft as the owner's console shows it: each bullet's text and what it is based on (the cited moments'
        time, app and reference, which the Memory screen opens under the owner's own view; never sent anywhere), and
        the note text Share would start from."""
        bullets = [{"id": b["id"], "text": b["text"], "edited": bool(b.get("edited")), "by_owner": bool(b.get("by_owner")),
                    "cites": [{k: c[k] for k in ("timestamp", "app", "ref")} for c in b.get("cites") or []]}
                   for b in dr["bullets"]]
        return {"id": dr["id"], "project_id": dr["project_id"], "project": dr["project"], "type": dr["type"], "state": dr["state"],
                "bullets": bullets, "created": dr["created"], "updated": dr["updated"], "origin": dr.get("origin", "agent"),
                "published": dr.get("published") or [], "note_text": note_text(dr)}

    def drafts(self, project_id: str | None = None) -> list[dict]:
        return [self.view(x) for x in _newest_first(x for x in self._data()["drafts"].values()
                                                     if project_id is None or x["project_id"] == project_id)]

    def get(self, did: str) -> dict | None:
        x = self._data()["drafts"].get(did or "")
        return dict(x) if x else None

    def _require(self, d: dict, did: str) -> dict:
        from .service import TeamError

        x = d["drafts"].get(did or "")
        if x is None:
            raise TeamError("No draft with that id.", 404)
        return x

    def edit(self, did: str, *, state=None, bullets=None) -> dict:
        """The owner edits a draft: a new state, bullets rewritten, removed (left out) or added (no id: the owner's own
        words, with nothing cited). A rewritten bullet keeps what it was based on."""
        from .service import TeamError

        with self.team._writing():
            d = self._data()
            dr = self._require(d, did)
            if state is not None:
                if state not in STATUS_STATES:
                    raise TeamError(f"state is one of {', '.join(STATUS_STATES)}.")
                dr["state"] = state
            if bullets is not None:
                if not isinstance(bullets, list) or len(bullets) > 20:
                    raise TeamError("bullets is a list of {id?, text}.")
                have = {b["id"]: b for b in dr["bullets"]}
                out = []
                for b in bullets:
                    text = " ".join(str((b or {}).get("text") or "").split()) if isinstance(b, dict) else ""
                    if not text:
                        continue
                    if len(text) > 1000:
                        raise TeamError("Keep a bullet within 1000 characters.")
                    old = have.get((b or {}).get("id") or "")
                    if old is not None:
                        out.append({**old, "text": text, "edited": old.get("edited") or text != old["text"]})
                    else:
                        out.append({"id": uuid.uuid4().hex[:8], "text": text, "cites": [], "edited": True, "by_owner": True})
                if not out:
                    raise TeamError("A draft needs at least one bullet; discard it instead.")
                dr["bullets"] = out
            dr["updated"] = self._now()
            self._save(d)
        self._changed()
        return self.view(dr)

    def discard(self, did: str) -> dict:
        with self.team._writing():
            d = self._data()
            dr = self._require(d, did)
            d["drafts"].pop(dr["id"])
            self._save(d)
        self._changed()
        return {"discarded": dr["id"]}

    def citations(self, did: str) -> tuple[list[str], list[str]]:
        """(timestamps, refs) of every moment the draft's bullets cite: kept by the sharer's record (never shared)."""
        dr = self.get(did)
        cites = [c for b in (dr or {}).get("bullets") or [] for c in b.get("cites") or []]
        return sorted({c["timestamp"] for c in cites}), sorted({c["ref"] for c in cites})

    def mark_published(self, did: str, item_id: str, version: int) -> None:
        with self.team._writing():
            d = self._data()
            dr = d["drafts"].get(did or "")
            if dr is None:
                return
            dr.setdefault("published", []).append({"item_id": item_id, "version": version, "at": self._now()})
            self._save(d)
        self._changed()

    # ------------------------------------------------------------------ what removes them
    def _drop(self, gone: Callable[[dict], bool]) -> int:
        """Remove every bullet `gone` says yes to, and every draft left with no bullet. The caller holds the lock."""
        if not self.path.exists():
            return 0
        d = self._data()
        n = 0
        for did, dr in list(d["drafts"].items()):
            keep = [b for b in dr["bullets"] if not gone(b)]
            n += len(dr["bullets"]) - len(keep)
            if not keep:
                d["drafts"].pop(did)
            elif len(keep) != len(dr["bullets"]):
                dr["bullets"] = keep
        if n:
            self._save(d)
            self._changed()
        return n

    def forget_range(self, start: datetime, end: datetime) -> int:
        """Forget: every bullet citing a moment in [start, end], or one memory no longer holds (a merged moment can
        reach into the range from before it; the index store has already run)."""
        if not self.path.exists():
            return 0
        with self.team._writing():
            refs = {c["ref"] for dr in self._data()["drafts"].values() for b in dr["bullets"] for c in b.get("cites") or []}
            alive = self.team.resolve_refs(refs) if self.team.resolve_refs is not None and refs else refs

            def gone(b: dict) -> bool:
                return any((t := _parse(c["timestamp"])) is not None and start <= t <= end or c["ref"] not in alive
                           for c in b.get("cites") or [])

            return self._drop(gone)

    def reconcile(self, reason: str) -> int:
        """A new exclusion or retention: every bullet citing a moment the index no longer holds."""
        if self.team.resolve_refs is None or not self.path.exists():
            return 0
        with self.team._writing():
            refs = {c["ref"] for dr in self._data()["drafts"].values() for b in dr["bullets"] for c in b.get("cites") or []}
            alive = self.team.resolve_refs(refs) if refs else set()
            return self._drop(lambda b: any(c["ref"] not in alive for c in b.get("cites") or []))

    def drop_project(self, project_id: str) -> int:
        """A deleted project takes its drafts and its run record with it."""
        if not self.path.exists():
            return 0
        with self.team._writing():
            d = self._data()
            gone = [k for k, x in d["drafts"].items() if x["project_id"] == project_id]
            for k in gone:
                d["drafts"].pop(k)
            d["runs"].pop(project_id, None)
            self._save(d)
        self._changed()
        return len(gone)


def _newest_first(drafts) -> list[dict]:
    """Newest first; drafts made in the same second in the order they were saved (the file keeps insertion order)."""
    return sorted(reversed(list(drafts)), key=lambda x: x["created"], reverse=True)


def note_text(dr: dict) -> str:
    """The note a draft becomes: one line per bullet."""
    return "\n".join(f"- {b['text']}" for b in dr["bullets"])
