"""What the team learning agent suggested, and the owner's choices about teammates' items.

`<home>/team/suggestions.json` (0600) holds:
  suggestions  what the agent proposed and memoryd kept: the teammate's step and a sentence quoted from it, the owner's
               step it relates to, what to adopt and why (memory-derived: the model wrote it from the owner's workflow
               and a teammate's item), plus the citations of the owner's workflow it was built on, kept for Forget
  runs         per (workflow, item) pair: when the owner last started the agent, which suggestions it kept and, in
               plain words with step numbers only, why memoryd dropped others (no content)
  kept         teammates' skills the owner kept as drafts: item id -> when (no content)

The promises, as they apply here:
- The model proposes, memoryd checks (`submit`). A suggestion is kept only if the teammate's step exists and contains
  the quote word for word (spacing, quote marks and case aside), the owner's step exists if one is named, the run has
  fewer than three, and it is within the size limits. Otherwise it is dropped and the agent is told why.
- The agent works only on the pair the owner chose. `bind` ties the run's token to that pair for exactly the length
  of the run (in memory, never on disk); the tools refuse any other token, item or workflow.
- A suggestion changes nothing by itself. `adopt` appends one line to the owner's notes through the catalog's
  correction path (the caller passes it in), and nothing else.
- Forgettable. The file is part of the team store (`TeamService.store_paths`, `forget_range`, `reconcile`): Forget
  deletes every suggestion built on a workflow that cited the range, a new exclusion every one citing a purged moment,
  and retention every one whose step's evidence expired; all three also delete one whose workflow the catalog took
  evidence or text out of after it was made. A teammate's item that leaves the library (withdrawn, unpinned) takes its
  suggestions with it (`reconcile_library`, called by TeamService after every scan and unpin).
"""

from __future__ import annotations

import re
import threading
import unicodedata
import uuid
from datetime import datetime
from pathlib import Path
from typing import Callable

from ..db import iso
from ..files import read_json, secure_dir, write_json
from .projection import cited

MAX_SUGGESTIONS = 3
QUOTE_MIN, QUOTE_MAX, WHAT_MAX, WHY_MAX = 12, 300, 200, 300
NO_RUN = ("There is no comparison to work on: the owner starts this agent from a comparison on the Team screen, and "
          "these tools work only during that run.")
FORMAT = 1

_QUOTES = str.maketrans({"“": '"', "”": '"', "„": '"', "‘": "'", "’": "'", "‚": "'", "–": "-", "—": "-", " ": " "})


def norm(text: str) -> str:
    """Text as the quote check compares it: Unicode-normalised, straight quotes and dashes, one space, no case, and no
    sentence punctuation or quote marks at either end (a quoted sentence may end where the line goes on)."""
    t = unicodedata.normalize("NFKC", text or "").translate(_QUOTES)
    t = " ".join(t.split()).casefold()
    return t.strip(" \"'.,;:!?")


def step_texts(content: dict, n: int) -> list[str] | None:
    """The strings of a teammate's workflow step `n` a quote may come from (name, description, procedure lines), or None
    when the item has no such step."""
    steps = (content.get("workflow") or {}).get("steps") or [] if isinstance(content, dict) else []
    if not isinstance(n, int) or isinstance(n, bool) or not 1 <= n <= len(steps):
        return None
    s = steps[n - 1] if isinstance(steps[n - 1], dict) else {}
    out = [s.get("name"), s.get("description"), *((p or {}).get("text") for p in s.get("procedure") or [])]
    return [x for x in out if isinstance(x, str) and x.strip()]


def quoted_in(quote: str, texts: list[str]) -> bool:
    q = norm(quote)
    return bool(q) and any(q in norm(t) for t in texts)


def _step_count(content: dict) -> int:
    return len((content.get("workflow") or {}).get("steps") or [])


def _sentences(text: str) -> int:
    return len([s for s in re.split(r"(?<=[.!?])\s+(?=[A-Z0-9\"“])", text.strip()) if s.strip()])


class Learning:
    """The suggestion store and the run binding. Writes hold the team state's lock (`team._writing`), so the running
    memoryd and the `memoryd team` command on the same home never interleave."""

    def __init__(self, path: Path, team):
        self.path = Path(path)
        self.team = team
        self._bound: dict[str, dict] = {}  # run token -> the owner's chosen pair (in memory only)
        self._mem = threading.Lock()

    # ------------------------------------------------------------------ the file
    def _data(self) -> dict:
        d = read_json(self.path, None)
        if not isinstance(d, dict) or d.get("format") != FORMAT:
            d = {"format": FORMAT}
        for k in ("suggestions", "runs", "kept"):
            if not isinstance(d.get(k), dict):
                d[k] = {}
        return d

    def _save(self, d: dict) -> None:
        secure_dir(self.path.parent)
        write_json(self.path, d)

    def _now(self) -> str:
        return iso(self.team.clock())

    def _changed(self, space: str | None) -> None:
        if self.team.events is not None:
            self.team.events.publish("team", space=space, change="suggestions")

    @staticmethod
    def pair(workflow_id: str, item_id: str) -> str:
        return f"{workflow_id}/{item_id}"

    def paths(self) -> list[Path]:
        return [self.path] if self.path.exists() else []

    # ------------------------------------------------------------------ the owner starts a run
    def _teammate_item(self, item_id: str) -> dict:
        from .service import TeamError

        e = self.team.library.find(item_id or "")
        if e is None or e.get("kind") != "workflow" or e.get("own"):
            raise TeamError("Choose a teammate's workflow from your team library.", 404)
        return e

    def begin(self, workflow_id: str, item_id: str) -> dict:
        """The owner asked for suggestions on one pair: check the pair, clear that pair's earlier suggestions that were
        not adopted (the owner asked again), and open the run's record."""
        e = self._teammate_item(item_id)
        _, _, src = self.team._side({"workflow": workflow_id})  # yours, reviewed, not archived (raises otherwise)
        wid = src["workflow"]
        with self.team._writing():
            d = self._data()
            key = self.pair(wid, e["id"])
            d["suggestions"] = {k: s for k, s in d["suggestions"].items()
                                if not (self.pair(s["workflow_id"], s["item"]["id"]) == key and s["state"] == "new")}
            run = {"workflow_id": wid, "item_id": e["id"], "started_at": self._now(), "state": "starting", "finished_at": None,
                   "error": None, "accepted": [], "dropped": []}
            d["runs"][key] = run
            self._save(d)
        self._changed(e["space"])
        return dict(run)

    def bind(self, token: str, workflow_id: str, item_id: str) -> None:
        """The run's token may now read that one item and submit suggestions for that one pair, until `unbind`."""
        with self._mem:
            self._bound[token] = {"workflow_id": workflow_id, "item_id": item_id}
        self._set_run(workflow_id, item_id, state="running")

    def unbind(self, token: str, ended: str, error: str | None = None) -> None:
        with self._mem:
            b = self._bound.pop(token, None)
        if b is not None:
            self._set_run(b["workflow_id"], b["item_id"], state=ended, finished_at=self._now(), error=error)

    def bound(self, token: str | None) -> dict | None:
        with self._mem:
            b = self._bound.get(token or "")
            return dict(b) if b else None

    def _set_run(self, workflow_id: str, item_id: str, **fields) -> None:
        with self.team._writing():
            d = self._data()
            run = d["runs"].get(self.pair(workflow_id, item_id))
            if run is None:
                return
            run.update(fields)
            self._save(d)
        self._changed(None)

    def run(self, workflow_id: str, item_id: str) -> dict | None:
        r = self._data()["runs"].get(self.pair(workflow_id, item_id))
        return dict(r) if r else None

    # ------------------------------------------------------------------ the agent's two tools
    def item_for(self, token: str | None, item_id: str) -> tuple[dict | None, str | None]:
        """The library entry the run may read, or (None, why not)."""
        b = self.bound(token)
        if b is None:
            return None, NO_RUN
        if item_id != b["item_id"]:
            return None, f"This run compares the owner's workflow with item {b['item_id']} only. Read that one."
        e = self.team.library.find(item_id)
        if e is None or e.get("kind") != "workflow" or e.get("own"):
            return None, "The teammate's item is no longer in the owner's team library."
        return e, None

    def submit(self, token: str | None, *, their_step, quote, your_step, what, why, mask: Callable[[str], str]) -> tuple[dict | None, str]:
        """Check one suggestion and keep it, or say in plain words why it was dropped. `mask` is the agent's own masking
        (what it saw), so the quote is compared with the text exactly as the agent was given it."""
        b = self.bound(token)
        if b is None:
            return None, NO_RUN
        wid, iid = b["workflow_id"], b["item_id"]
        e = self.team.library.find(iid)
        if e is None or e.get("kind") != "workflow" or e.get("own"):
            return None, "The teammate's item is no longer in the owner's team library, so nothing more can be suggested."
        w = self.team._workflow_get(wid) if self.team._workflow_get else None
        if w is None:
            return None, "The owner's workflow is no longer there, so nothing more can be suggested."
        with self.team._writing():
            d = self._data()
            run = d["runs"].get(self.pair(wid, iid)) or {"accepted": [], "dropped": []}

            def drop(reason: str) -> tuple[None, str]:
                run.setdefault("dropped", []).append({"their_step": their_step if isinstance(their_step, int) else None, "reason": reason})
                d["runs"][self.pair(wid, iid)] = run
                self._save(d)
                return None, reason

            if len(run.get("accepted") or []) >= MAX_SUGGESTIONS:
                return drop(f"This run already has {MAX_SUGGESTIONS} suggestions, the most memoryd keeps. Stop submitting.")
            content = e["content"]
            texts = step_texts(content, their_step)
            if texts is None:
                return drop(f"Their item has steps 1 to {_step_count(content)}; step {their_step} does not exist.")
            q = " ".join(str(quote or "").split())
            if not QUOTE_MIN <= len(q) <= QUOTE_MAX:
                return drop(f"A quote is one sentence of {QUOTE_MIN} to {QUOTE_MAX} characters; this one has {len(q)}.")
            if not quoted_in(q, [mask(t) for t in texts]):
                return drop(f"The quote is not word for word in their step {their_step}. Copy one sentence exactly as team_item showed it.")
            stages = w.get("stages") or []
            mine = your_step if your_step not in (None, 0) else None
            if mine is not None and (not isinstance(mine, int) or isinstance(mine, bool) or not 1 <= mine <= len(stages)):
                return drop(f"The owner's workflow has steps 1 to {len(stages)}; step {mine} does not exist. "
                            "Leave your_step out for a step that would be new.")
            what_t, why_t = " ".join(str(what or "").split()), " ".join(str(why or "").split())
            if not what_t or len(what_t) > WHAT_MAX:
                return drop(f"`what` is one short instruction of 1 to {WHAT_MAX} characters; this one has {len(what_t)}.")
            if not why_t or len(why_t) > WHY_MAX or _sentences(why_t) > 2:
                return drop(f"`why` is one or two sentences of 1 to {WHY_MAX} characters; this one has {len(why_t)}.")
            steps = (content.get("workflow") or {}).get("steps") or []
            ts, refs = cited(w)
            step_refs = cited(stages[mine - 1])[1] if mine else refs
            sid = uuid.uuid4().hex[:16]
            s = {"id": sid, "workflow_id": wid,
                 "item": {"id": e["id"], "space": e["space"], "author": e["author"], "author_name": e.get("author_name"),
                          "version": e["version"], "title": (content.get("workflow") or {}).get("title")},
                 "their_step": their_step, "their_step_name": (steps[their_step - 1] or {}).get("name"), "quote": mask(q),
                 "your_step": mine, "your_step_name": (stages[mine - 1] or {}).get("name") if mine else None,
                 "what": mask(what_t), "why": mask(why_t), "created": self._now(), "state": "new", "adopted_at": None, "note": None,
                 "timestamps": ts, "refs": refs, "step_refs": step_refs}
            d["suggestions"][sid] = s
            run.setdefault("accepted", []).append(sid)
            d["runs"][self.pair(wid, iid)] = run
            self._save(d)
        self._changed(e["space"])
        return s, f"Kept ({len(run['accepted'])} of at most {MAX_SUGGESTIONS})."

    # ------------------------------------------------------------------ the owner's view and choices
    @staticmethod
    def view(s: dict) -> dict:
        """A suggestion as the console shows it: no citations (those stay here, for Forget)."""
        it = s["item"]
        return {"id": s["id"], "workflow_id": s["workflow_id"], "item_id": it["id"], "space": it["space"], "author": it["author"],
                "author_name": it.get("author_name"), "item_title": it.get("title"), "item_version": it["version"],
                **{k: s.get(k) for k in ("their_step", "their_step_name", "quote", "your_step", "your_step_name", "what", "why",
                                         "created", "state", "adopted_at", "note")}}

    def suggestions(self, workflow_id: str | None = None, item_id: str | None = None) -> list[dict]:
        """Kept suggestions, oldest first. Reading changes nothing: one whose item left the library is not shown (and is
        deleted by the next scan or unpin)."""
        present = {p.stem for p in self.team.library.paths()}
        out = [self.view(s) for s in self._data()["suggestions"].values()
               if (workflow_id is None or s["workflow_id"] == workflow_id) and (item_id is None or s["item"]["id"] == item_id)
               and s["item"]["id"] in present]
        return sorted(out, key=lambda s: s["created"] or "")  # stable: the order they were kept in

    def _get(self, d: dict, sid: str) -> dict:
        from .service import TeamError

        s = d["suggestions"].get(sid or "")
        if s is None or self.team.library.find(s["item"]["id"]) is None:
            raise TeamError("No suggestion with that id.", 404)
        return s

    def adopt(self, sid: str, append_note: Callable[[str, str], None]) -> dict:
        """The owner's press: append "Adopted from <author>'s "<title>": <what>" to their notes on the workflow (through
        `append_note`, the catalog's correction path) and mark the suggestion adopted. Nothing else changes."""
        from .service import TeamError

        with self.team._writing():
            d = self._data()
            s = self._get(d, sid)
            if s["state"] == "adopted":
                raise TeamError("You already adopted this suggestion.", 409)
            line = f"Adopted from {s['item'].get('author_name') or 'a teammate'}'s \"{s['item'].get('title') or 'shared workflow'}\": {s['what']}"
            append_note(s["workflow_id"], line)
            s.update(state="adopted", adopted_at=self._now(), note=line)
            self._save(d)
        self._changed(s["item"]["space"])
        return {"suggestion": self.view(s), "note": line, "workflow_id": s["workflow_id"]}

    def dismiss(self, sid: str) -> dict:
        with self.team._writing():
            d = self._data()
            s = self._get(d, sid)
            d["suggestions"].pop(s["id"])
            self._save(d)
        self._changed(s["item"]["space"])
        return {"dismissed": s["id"]}

    def kept(self) -> dict[str, str]:
        return dict(self._data()["kept"])

    def keep(self, item_id: str, keep: bool) -> dict:
        """Keep a teammate's skill as a draft for yourself (never installed), or stop keeping it."""
        from .service import TeamError

        e = self.team.library.find(item_id or "")
        if e is None or e.get("kind") != "skill" or e.get("own"):
            raise TeamError("Choose a teammate's skill from your team library.", 404)
        with self.team._writing():
            d = self._data()
            if keep:
                d["kept"].setdefault(e["id"], self._now())
            else:
                d["kept"].pop(e["id"], None)
            self._save(d)
        self._changed(e["space"])
        return {"id": e["id"], "kept": d["kept"].get(e["id"])}

    # ------------------------------------------------------------------ what removes them
    def _drop(self, keep: Callable[[dict], bool]) -> int:
        """Delete every suggestion `keep` says no to. The caller holds the team lock."""
        if not self.path.exists():
            return 0
        d = self._data()
        gone = [k for k, s in d["suggestions"].items() if not keep(s)]
        if not gone:
            return 0
        for k in gone:
            d["suggestions"].pop(k)
        for run in d["runs"].values():
            run["accepted"] = [x for x in run.get("accepted") or [] if x not in gone]
        self._save(d)
        self._changed(None)
        return len(gone)

    def reconcile_library(self) -> int:
        """After a scan or an unpin: a suggestion whose teammate's item left the library goes, and so does one whose item
        was updated so that the quote is no longer in its step. Runs and kept skills of items that left go too."""
        if not self.path.exists():
            return 0
        with self.team._writing():
            lib = {e["id"]: e for e in self.team.library.entries()}

            def keep(s: dict) -> bool:
                e = lib.get(s["item"]["id"])
                if e is None or e.get("own") or e.get("author") != s["item"]["author"]:
                    return False
                if e["version"] != s["item"]["version"]:
                    texts = step_texts(e["content"], s["their_step"])
                    if texts is None or not quoted_in(s["quote"], texts):
                        return False
                    s["item"]["version"] = e["version"]
                return True

            n = self._drop(keep)
            d = self._data()
            runs = {k: r for k, r in d["runs"].items() if r.get("item_id") in lib}
            kept = {k: v for k, v in d["kept"].items() if k in lib}
            if runs != d["runs"] or kept != d["kept"]:
                d["runs"], d["kept"] = runs, kept
                self._save(d)
            return n

    def _lost_since(self, s: dict) -> bool:
        """The catalog took evidence or text out of the suggestion's workflow after it was made (Forget or an exclusion
        reached it), so the model's words may repeat what was removed."""
        from .service import _parse

        w = self.team._workflow_get(s["workflow_id"]) if self.team._workflow_get else None
        made = _parse(s.get("created"))
        if w is None:
            return True
        return made is not None and any((at := _parse((w.get(k) or {}).get("at"))) is not None and at >= made
                                        for k in ("evidenceDeleted", "textRemoved"))

    def forget_range(self, start: datetime, end: datetime) -> int:
        """Forget: every suggestion built on a workflow that cited a moment in [start, end], or that the catalog changed."""
        from .service import _parse

        if not self.path.exists():
            return 0
        with self.team._writing():
            return self._drop(lambda s: not (any((t := _parse(ts)) is not None and start <= t <= end for ts in s.get("timestamps") or [])
                                             or self._lost_since(s)))

    def reconcile(self, reason: str) -> int:
        """The index lost moments. "excluded": every suggestion citing one goes. "expired": every one whose own step's
        evidence (the whole workflow's, for a new step) is gone."""
        resolve = self.team.resolve_refs
        if resolve is None or not self.path.exists():
            return 0
        with self.team._writing():
            d = self._data()
            wanted = {r for s in d["suggestions"].values() for r in (s.get("refs") or []) + (s.get("step_refs") or [])}
            alive = resolve(wanted) if wanted else set()

            def keep(s: dict) -> bool:
                refs = s.get("refs") if reason == "excluded" else s.get("step_refs")
                return all(r in alive for r in refs or []) and not self._lost_since(s)

            return self._drop(keep)
