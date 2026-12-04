"""Skill learning: what the learner may see of the skills that exist, the checks before one of its drafts is saved,
and the owner's Skills screen (every skill, its evidence, edit, install, dismiss). Forget reaches it as a store.

The learner is a routine (builtin/skill-learner): a model reads the owner's recent work through the ordinary read
tools, inside its own grant, and proposes at most one small skill per run through `skill_save`. memoryd decides:

  - the form holds (rules.py: sizes, a usable name, three scenarios, no private identifiers, no code);
  - every quote is word for word in a moment the learner could read, by the catalog's verifier (evidence.Resolver,
    the same check a workflow publish passes), and the quotes come from at least two different days;
  - nothing else was saved in this run (a run is its token: minted for the run, revoked when it ends);
  - the name is not one the owner dismissed, nor a skill that is not the learner's;
  - an update changes only a draft the learner wrote and the owner has not edited since (a hash of what it last wrote).

A saved skill is a draft in <home>/skills/ (store.py). Only the owner's Install writes it into an agent's folder,
through the one install path workflow drafts use (drafting.write_skill), and leaves an owner receipt.

The learner never reads the owner's chats with other AI tools: those are outside what the owner consented to here.
"""

from __future__ import annotations

import hashlib
import threading
from collections import Counter, OrderedDict
from datetime import datetime
from pathlib import Path

from ..db import iso
from ..files import read_json
from ..workflows.drafting import skill_body, skill_targets, write_skill
from ..workflows.evidence import Resolver, Sources, cited_refs, parse_ts
from . import rules
from .rules import Refused
from .store import LearnedSkills, content_sha, new_id

ROUTINE = "skill-learner"
CLIENT = "ml_skill_learner"
PURPOSE = "skill_learning"
MARKER = ".memorylayer-skill.json"  # next to an installed learned skill: ids only, no content
WORKFLOW_MARKER = ".memorylayer-workflow.json"  # next to an installed workflow skill (drafting.install_skill)
RUNS_KEPT = 64


def run_key(token: str | None) -> str:
    """A run is its token: one per run, revoked when the run ends. Only its hash is held, in memory."""
    return hashlib.sha256((token or "").encode("utf-8")).hexdigest()


def skill_home(rt) -> Path:
    """Where Install writes on this machine (as control.py's install route): the sandbox writes into its own folder."""
    return rt.settings.home / "agent-home" if getattr(rt.settings, "demo", False) else Path.home()


def _norm(text: str | None) -> str:
    return " ".join((text or "").lower().split())


def _file_state(path: Path, body: str) -> str:
    try:
        return "matches" if path.read_text(encoding="utf-8") == body else "differs"
    except FileNotFoundError:
        return "missing"
    except OSError:
        return "unreadable"


class SkillLearning:
    def __init__(self, rt):
        self.rt = rt
        self.store = LearnedSkills(rt.settings.home / "skills")
        self._runs: OrderedDict[str, dict] = OrderedDict()
        self._lock = threading.RLock()
        self.install_home: Path | None = None  # tests point Install at a temp folder; otherwise skill_home(rt)

    @classmethod
    def for_runtime(cls, rt) -> "SkillLearning":
        return cls(rt)

    def store_paths(self) -> list[Path]:
        return self.store.paths()

    def now(self) -> str:
        return iso(self.rt.clock())

    def home(self) -> Path:
        """The home whose agents' skill folders Install writes into (skill_targets of it)."""
        return self.install_home or skill_home(self.rt)

    # ---------------------------------------------------------------- one run of the learner
    def _run(self, token: str | None) -> dict:
        k = run_key(token)
        with self._lock:
            r = self._runs.get(k)
            if r is None:
                r = self._runs[k] = {"inventory": False, "saved": None, "attempts": 0}
                while len(self._runs) > RUNS_KEPT:
                    self._runs.popitem(last=False)
            return r

    def saved_this_run(self, token: str | None) -> bool:
        return bool(self._run(token)["saved"])

    # ---------------------------------------------------------------- what exists (skill_inventory)
    def inventory(self, token: str | None, resolver: Resolver, query: str | None = None) -> tuple[list[dict], Counter]:
        """The skills the learner may be told about, each [{kind, name, description, yours, installed, moments}], and
        what was held back, counted by reason. A skill is listed only when every moment it was made from is still in
        memory and inside the learner's scope: its name and words were written from them."""
        self._run(token)["inventory"] = True
        words = _norm(query).split()
        out: list[dict] = []
        held: Counter = Counter()
        installed = self._installed_names()

        def add(kind: str, refs, name, description, **extra) -> None:
            refs = [r for r in refs if r]
            if words and not all(w in _norm(f"{name} {description}") for w in words):
                return
            vis = resolver.visible(refs)
            if not refs or any(r not in vis for r in refs):
                held["outside_scope"] += 1
                return
            out.append({"kind": kind, "name": name, "description": description, "installed": name in installed,
                        "moments": [vis[r] for r in dict.fromkeys(refs)], **extra})

        for d in self.store.drafts():
            add("learned", [e.get("ref") for e in d.get("evidence") or []], d["name"], d.get("description") or "",
                yours=self.store.owned(d))
        cat = self.rt.catalog
        for wid, d in (self.rt.drafts.skills() if self.rt.drafts is not None else {}).items():
            w = cat.get(wid) if cat is not None else None
            add("from_workflow", sorted(cited_refs(w)) if w else [], d.get("name") or "", d.get("description") or "", yours=False)
        for x in self.store.dismissed():
            add("dismissed", x.get("refs") or [], x["name"], "", yours=False)
        listed = {e["name"] for e in out}
        held["installed_elsewhere"] += sum(1 for n in installed if n not in listed)
        return out, +held

    def own_draft(self, token: str | None, resolver: Resolver, name: str) -> tuple[dict, list]:
        """One of the learner's own drafts in full, to improve it: only while it is unedited and inside its scope."""
        self._run(token)["inventory"] = True
        d = self.store.by_name(_norm(name))
        if d is None or not self.store.owned(d):
            raise Refused("not_yours", "Only a learned draft listed as yours (written by you, unedited since) can be read in full.")
        refs = [e.get("ref") for e in d.get("evidence") or [] if e.get("ref")]
        vis = resolver.visible(refs)
        if any(r not in vis for r in refs):
            raise Refused("not_yours", "That draft was learned from moments outside your access now.")
        return d, [vis[r] for r in dict.fromkeys(refs)]

    # ---------------------------------------------------------------- one proposal (skill_save)
    def save(self, token: str | None, resolver: Resolver, *, name, description, instructions, evidence, scenarios) -> tuple[dict, bool]:
        """Check one proposed skill and keep it as a draft, or raise Refused with the reason. Returns (draft, updated)."""
        with self._lock:
            run = self._run(token)
            if run["saved"]:
                raise Refused("already_saved", "A skill was already saved in this run. Nothing else is saved until the next run.")
            if not run["inventory"]:
                raise Refused("inventory_first", "Call skill_inventory before saving, so you do not propose a skill that exists.")
            if run["attempts"] >= rules.SAVE_ATTEMPTS:
                raise Refused("too_many_attempts", f"{rules.SAVE_ATTEMPTS} saves were refused in this run. Stop and report it.")
            run["attempts"] += 1
            name, description, instructions, ev, scenarios = rules.check_form(name, description, instructions, evidence, scenarios)
            current = self._owner_checks(name, description)
            points = []
            for k, e in enumerate(ev):  # the catalog's verifier: exact words, that second, that app, inside the grant
                p = resolver.quoted(e["timestamp"], e["app"], e["quote"])
                if p is None:
                    raise Refused("quote_not_found", f"evidence[{k}]: the quote is not word for word in a screen or input moment "
                                                     "you could read at that timestamp and app. Copy the exact timestamp, app "
                                                     "and text a tool returned.")
                if any(p.moment.ref == q.moment.ref for q, _ in points):
                    raise Refused("evidence_form", f"evidence[{k}] cites the same moment as an earlier quote. Each quote "
                                                   "must come from its own moment.")
                points.append((p, e["quote"]))
            if len({p.moment.ts.astimezone().date() for p, _ in points}) < 2:
                raise Refused("one_day", "Every quote is from one day. Save a skill only for a method seen on two different "
                                         "days.")
            if self._specific(points, [name, description, instructions, *scenarios]):
                raise Refused("specifics", "The skill repeats an identifier from memory (a number, amount, version or id). "
                                           "Write it for any occasion.")
            now = self.now()
            draft = {"id": current["id"] if current else new_id(), "name": name, "description": description,
                     "instructions": instructions, "evidence": [{**p.evidence(), "quote": q} for p, q in points],
                     "scenarios": scenarios, "createdAt": current["createdAt"] if current else now, "updatedAt": now,
                     "revision": (current.get("revision") or 1) + 1 if current else 1, "editedAt": None,
                     "installed": current.get("installed") if current else None, "by": ROUTINE}
            self.store.put(draft, by_learner=True)
            run["saved"] = draft["id"]
            return draft, current is not None

    def _specific(self, points, texts: list[str]) -> bool:
        """Whether the skill copies an identifier with a digit from its quotes or from any moment memory holds."""
        found = rules.specifics(texts)
        if not found:
            return False
        quoted = rules.specifics([q for _, q in points])
        return bool(found & quoted) or bool(Sources(self.rt.index).holds(found - quoted))

    def _owner_checks(self, name: str, description: str) -> dict | None:
        """The owner's decisions and other skills come first. Returns the learner's own draft this updates, or None."""
        if self.store.is_dismissed(name):
            raise Refused("dismissed", "The owner dismissed a skill with this name. Do not propose it again.")
        current = self.store.by_name(name)
        if current is not None and not self.store.owned(current):
            raise Refused("owner_edited", "The owner edited this skill since you wrote it. Leave it as it is.")
        if current is None and name in self._taken_names():
            raise Refused("name_taken", "A skill with this name exists and is not yours to change. If it covers the method, "
                                        "save nothing; otherwise choose another name.")
        others = [d.get("description") for d in self.store.drafts() if not current or d["id"] != current["id"]]
        others += [d.get("description") for d in (self.rt.drafts.skills() if self.rt.drafts is not None else {}).values()]
        if _norm(description) in {_norm(x) for x in others if x}:
            raise Refused("duplicate", "Another skill already has this description. Save nothing, or update your own.")
        if current is None and len(self.store.drafts()) >= rules.MAX_DRAFTS:
            raise Refused("too_many_drafts", "The owner has not reviewed the drafts waiting. Save nothing new this run.")
        return current

    def _taken_names(self) -> set[str]:
        """Names a new learned draft may not take: a workflow draft's, or any folder in the agents' skill folders (the
        owner's own skills among them; only folder names are read)."""
        names = {d.get("name") for d in (self.rt.drafts.skills() if self.rt.drafts is not None else {}).values()}
        for root in skill_targets(self.home()):
            if root.is_dir():
                names |= {p.name for p in root.iterdir() if p.is_dir()}
        return {n for n in names if n}

    def _installed_names(self) -> set[str]:
        return {x["name"] for x in self._scan()}

    # ---------------------------------------------------------------- the owner's Skills screen
    def overview(self) -> dict:
        """Everything the Skills screen shows in one read. Evidence is rendered from memory as it is now."""
        installed = self._scan()
        drafts = self.rt.drafts.skills() if self.rt.drafts is not None else {}
        cat = self.rt.catalog
        from_wf = []
        for wid, d in drafts.items():
            w = cat.get(wid) if cat is not None else None
            from_wf.append({**{k: d.get(k) for k in ("name", "description", "instructions", "createdAt", "by", "installed",
                                                       "workflowRevision")},
                            "workflowId": wid, "workflowTitle": (w or {}).get("title"), "workflowExists": w is not None,
                            "installState": self._install_state(d)})
        return {"learned": [self.owner_view(d) for d in self.store.drafts()], "fromWorkflows": from_wf,
                "installed": self._installed_view(installed, drafts), "dismissed": [{"name": x["name"], "at": x.get("at")}
                                                                                   for x in self.store.dismissed()],
                "targets": [str(t) for t in skill_targets(self.home())], "learner": self.learner_view(),
                "removals": list(reversed(self.store.removals()))}

    def owner_view(self, d: dict) -> dict:
        refs = [e.get("ref") for e in d.get("evidence") or [] if e.get("ref")]
        found = self.rt.index.moments_by_refs(refs)
        evidence = []
        for e in d.get("evidence") or []:
            m = found.get(e.get("ref"))
            if m is None:  # memory no longer holds it: the quote is not shown (Forget deletes the draft itself)
                evidence.append({**{k: e.get(k) for k in ("timestamp", "app", "source", "ref")}, "sourceUnavailable": True})
            else:
                evidence.append({**e, "detail": m.text, "window": m.window})
        return {**{k: d.get(k) for k in ("id", "name", "description", "instructions", "scenarios", "createdAt", "updatedAt",
                                          "revision", "editedAt", "installed", "by")},
                "evidence": evidence, "yours": self.store.owned(d), "installState": self._install_state(d)}

    def _install_state(self, d: dict) -> list[dict]:
        """Each file this draft was installed to, and whether it still holds exactly what the draft would install now."""
        body = skill_body(d.get("name") or "", d.get("description") or "", d.get("instructions") or "")
        return [{"path": p, "state": _file_state(Path(p), body)} for p in ((d.get("installed") or {}).get("paths") or [])]

    def _scan(self) -> list[dict]:
        """Skills Memory Layer installed into the agents' folders (a marker file next to SKILL.md says so)."""
        out = []
        for root in skill_targets(self.home()):
            if not root.is_dir():
                continue
            for folder in sorted(p for p in root.iterdir() if p.is_dir()):
                for marker, source in ((MARKER, "learned"), (WORKFLOW_MARKER, "workflow")):
                    link = read_json(folder / marker, None)
                    if isinstance(link, dict) and (folder / "SKILL.md").is_file():
                        out.append({"name": folder.name, "root": str(root), "path": str(folder / "SKILL.md"), "source": source,
                                    "link": link})
                        break
        return out

    def _installed_view(self, found: list[dict], drafts: dict) -> list[dict]:
        by_name: dict[str, dict] = {}
        for x in found:
            if x["source"] == "learned":
                sid = x["link"].get("learnedSkillId")
                d = self.store.get(sid) if isinstance(sid, str) else None
                ref = {"skillId": sid}
            else:
                wid = x["link"].get("workflowId")
                d = drafts.get(wid) if isinstance(wid, str) else None
                ref = {"workflowId": wid}
            state = _file_state(Path(x["path"]), skill_body(d["name"], d["description"], d["instructions"])) if d else "draft_deleted"
            entry = by_name.setdefault(x["name"], {"name": x["name"], "source": x["source"], **ref, "locations": []})
            entry["locations"].append({"root": x["root"], "path": x["path"], "state": state,
                                       "installedAt": x["link"].get("installedAt")})
        return list(by_name.values())

    def learner_view(self) -> dict:
        """The learner's switch, schedule, last runs and cost (the routines board's own view), or why it is not loaded.
        In the sandbox, `sample` says how the run "Replay" plays was made (memoryd/samples.py)."""
        from ..samples import for_settings
        from .replay import RECORDING

        board = self.rt.routines
        if board is not None and ROUTINE in board.declared:
            # sandbox only: how the replayable run was made (fixtures/skill_run), so the console labels it truthfully
            return {"available": True, "client_id": CLIENT, **board.view(board.get(ROUTINE)),
                    "sample": for_settings(self.rt.settings, RECORDING)}
        why = next((r["reason"] for r in (board.refused if board is not None else []) if r.get("id") == ROUTINE),
                   "the skill learner is not installed")
        return {"available": False, "id": ROUTINE, "client_id": CLIENT, "refused": why}

    def get(self, sid: str) -> dict:
        d = self.store.get(sid)
        if d is None:
            raise KeyError(sid)
        return d

    def edit(self, sid: str, body: dict) -> dict:
        """The owner's words replace the learner's. From then on the learner can no longer change this draft."""
        d = self.get(sid)
        rev = body.get("expected_revision")
        if rev is not None and rev != d.get("revision"):
            raise ValueError("this draft changed since you opened it; reload it and edit again")
        changes: dict = {}
        if body.get("name") is not None:
            n = rules.check_name(body["name"])
            if n != d["name"] and (self.store.by_name(n) or self.store.is_dismissed(n) or n in self._taken_names()):
                raise ValueError("another skill, a dismissed draft or a folder in your agents' skills already has that name")
            changes["name"] = n
        for field, most in (("description", 1000), ("instructions", 20000)):
            v = body.get(field)
            if v is not None:
                if not isinstance(v, str) or not v.strip() or len(v.strip()) > most:
                    raise ValueError(f"{field} must be 1 to {most} characters")
                changes[field] = v.strip()
        changes = {k: v for k, v in changes.items() if v != d.get(k)}
        if not changes:
            return self.owner_view(d)
        now = self.now()
        d = {**d, **changes, "revision": (d.get("revision") or 1) + 1, "editedAt": now, "updatedAt": now}
        self.store.put(d, by_learner=False)
        return self.owner_view(d)

    def install(self, sid: str) -> dict:
        """The owner pressed Install (after the confirmation that lists these folders). A folder there that holds
        another skill is never replaced. One owner receipt says what went into the agents' folders, by reference."""
        d = self.get(sid)
        home = self.home()
        for root in skill_targets(home):
            folder = root / d["name"]
            link = read_json(folder / MARKER, None)
            if folder.exists() and not (isinstance(link, dict) and link.get("learnedSkillId") == sid):
                raise ValueError(f"{folder} already holds another skill; rename this draft or remove that folder first")
        body = skill_body(d["name"], d["description"], d["instructions"])
        now = self.now()
        targets = skill_targets(home)
        self.rt.ledger.receipts.append({
            "ts": now, "tool": "install_skill", "client_id": "owner", "decision": "allow", "reason": "owner_request",
            "skill_id": sid, "released": [{"ref": e["ref"], "ts": e.get("timestamp"), "chars": 0} for e in d.get("evidence") or []
                                          if e.get("ref")],
            "derived_from": {"skill_id": sid, "chars": len(body), "folders": len(targets), "quotes_written": 0}})
        written = write_skill(home, d["name"], body, MARKER, {"learnedSkillId": sid, "installedAt": now})
        d = {**d, "installed": {"at": now, "paths": written}}
        self.store.put(d, by_learner=False)  # the content is unchanged, so the learner still owns it
        return self.owner_view(d)

    def dismiss(self, sid: str) -> dict:
        d = self.store.dismiss(sid, self.now())
        return {"dismissed": d["name"], "id": sid}

    # ---------------------------------------------------------------- Forget, exclusions, retention
    def _gone(self, refs_left: set[str], span: tuple[datetime, datetime] | None):
        def gone(e: dict) -> bool:
            if e.get("ref") not in refs_left:
                return True
            t = parse_ts(e.get("timestamp"))
            return bool(span and t is not None and span[0] <= t <= span[1])
        return gone

    def _evidence_refs(self) -> set[str]:
        refs = {e.get("ref") for d in self.store.drafts() for e in d.get("evidence") or []}
        refs |= {r for x in self.store.dismissed() for r in x.get("refs") or []}
        refs.discard(None)
        return refs

    def forget_range(self, start: datetime, end: datetime) -> dict | None:
        """A draft whose evidence came from a moment in the range (or one memory no longer holds) is deleted; it can be
        learned again from what remains. Registered after the index, so a moment Forget took no longer resolves."""
        left = set(self.rt.index.moments_by_refs(self._evidence_refs()))
        return self.store.remove_where(self._gone(left, (start, end)), reason="forget", at=self.now()) or None

    def reconcile(self, reason: str) -> dict | None:
        """A new exclusion purged moments, or retention expired them: drafts that stood on them go."""
        left = set(self.rt.index.moments_by_refs(self._evidence_refs()))
        return self.store.remove_where(self._gone(left, None), reason=reason, at=self.now()) or None

    def forget_preview(self, start: datetime, end: datetime) -> list[dict]:
        """The learned drafts Forget of [start, end] would delete, by name, so the owner is told which before they go."""
        doomed = Sources(self.rt.index).doomed(start, end, set())[0]
        gone = self._gone(set(self.rt.index.moments_by_refs(self._evidence_refs())) - doomed, (start, end))
        return [{"id": d["id"], "name": d["name"]} for d in self.store.drafts() if any(gone(e) for e in d.get("evidence") or [])]
