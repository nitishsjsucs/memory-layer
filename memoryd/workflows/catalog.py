"""The workflow catalog: what the agents have published, what the owner corrected, and the agents' shared workspace.

One JSON file (~/.memorylayer/workflows/catalog.json, mode 0600) with a backup of the previous version, both written
crash-safely (memoryd/files.py) under one lock. Identity and the owner's words are preserved:
- a workflow keeps its id; an agent may update it only by naming that id (same job: same trigger and outcome);
- fields the owner edited are never overwritten by an agent; corrections and answers stay attached;
- a workflow missing from a later cycle is never deleted (the owner can archive it);
- the last 10 versions of each workflow are kept, and the owner can restore one.

The catalog holds references, not memory. It keeps what the agents wrote (prose), the short quotes that were verified,
and references ({ref, timestamp, app}). The text, window title and speaker of a cited moment stay in the index and are
rendered at read time under the reader's own access (owner_view for the owner, agent_view for the workflow agents,
release.py for outside agents); a reference that no longer resolves shows nothing.

When cited moments leave the index (memoryd/stores.py):
- the owner's Forget and a new exclusion mean "this should not exist": quotes and evidence from those moments go from
  every workflow, every saved version, the backup and the drafts (with the agents' notes that could hold them). A
  workflow that lost any is reset to not reviewed, flagged for Maintain to rewrite from what remains, and noted; one
  left with no evidence at all is deleted with its versions.
  The agents' prose can still repeat what those moments said, so two more rules apply (_strip):
  - a record that lost a cited moment also loses the agents' uncited observations: variations, handoffs, open
    questions (the workflow's and each step's) and the agents' limitations. Notes memoryd itself added stay.
  - every agent-written string left, in every record, is checked for distinctive tokens (distinctive.py): identifiers
    from the removed quotes and, for Forget, from the text, window titles and URLs of every moment in the range, that
    no moment the index still holds (outside the range) and no quote that stays contains. Forget promises that what
    was only in the forgotten moments is gone; a word the owner's memory still holds elsewhere is not forgotten
    content, and blanking it would protect nothing and damage the workflow. A list item or step detail holding one is
    removed, an optional text is blanked, and a required name is replaced ("Untitled workflow", "Step 2"), with
    `textRemoved` recording which fields and why, so the console can say so.
  The owner's own words are never touched: fields the owner edited (userEdits, edited steps and details),
  userCorrection, the review note, and the profile. Forget only points them out: the same pass finds the details that
  only the forgotten moments held in the owner's text too (every record and saved version, the profile, star notes,
  and other stores' owner text through `owner_texts`), and returns where they are as `owner_words`, so the owner can
  remove them by hand.
- retention only ends how long verbatim memory is kept: quotes and evidence from expired moments go the same way, but
  the prose, step structure and timing numbers stay, marked expired, and a reviewed workflow stays reviewed.

Variables (variables.py) are the owner's: `variables` on a record, made and changed only through `variable()`, carried
over untouched by every agent publish and kept in its saved versions like any owner edit. Agents' suggestions sit apart
in `variableSuggestions` until the owner accepts or dismisses one (`dismissedVariables`: names not offered again).
Placing references in a field marks it the owner's with the value "variables" instead of True: agents can no longer
overwrite it, but the rest of the text is still the agents', so Forget's prose check still reads it. An example value is
captured text: Forget, a new exclusion and retention remove an example whose source moment goes (or, for Forget and
exclusions, whose value repeats a detail only the removed moments held), in every version and the backup; the
variable keeps its name and description. Suggestions go the same way, whole.
"""

from __future__ import annotations

import copy
import json
import os
import threading
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable

from ..db import iso
from ..files import read_json, secure_dir, write_atomic, write_json
from . import frame_layout as frames
from . import variables as vm
from . import workspace as wsm
from .distinctive import TOKEN, found, identifiers, vocabulary
from .evidence import (EVIDENCE_KEYS, NOTE_NO_PROCEDURE, NOTE_NO_SEQUENCE, NOTE_ONE_DAY, EvidenceError, OUTPUT_CONTRACT, Resolver,
                       Sources, cited_refs, distinct_days, frequency, live_ref, normalize_workflow, parse_ts, quality, quoted,
                       stage_refs)

SCHEMA = 2  # 2: evidence points are references only (no excerpt, window title or speaker)
MAX_BYTES = 32 * 1024 * 1024
MAX_VERSIONS = 10
TEXT_FIELDS = ("title", "description", "trigger", "outcome")
REVIEW_STATUSES = ("unreviewed", "needs_edits", "reviewed")
ANSWERS_HEADER = "\n\nWorkflow answers (user supplied):\n"
REVIEW_RESET = {"changed": "Changed since your review", "evidence_deleted": "Evidence was deleted since your review"}
REMOVED, EXPIRED = "removed", "expired"
NOTE_REMOVED = "(removed with deleted evidence)"
PLACEHOLDER_TITLE = "Untitled workflow"  # a workflow title that held a deleted detail (marked in textRemoved.renamed)
NOTE_DELETED = "Some evidence was deleted on "  # + day + the rest of the note (see _settle)
NOTE_EXPIRED = ("Some evidence has expired under your retention setting. Its quotes are gone; the steps, timings and "
                "descriptions it supported are kept.")
NOTE_TEXT_REMOVED = "Details from deleted evidence were removed from this workflow's text; the workflow agents will rewrite it."
UNCITED_LISTS = ("variations", "handoffs", "openQuestions")  # agent observations with no citation (limitations: see _own_note)
QUOTE_WITHHELD = "The moment this quote came from is gone or outside your access. Read the sources again before relying on it."
VARIABLES = "variables"  # a userEdits / userEdited value: the owner only placed variable references in this text


def _owners(marker) -> bool:
    """Text the owner wrote (an edit), as opposed to agents' text the owner only put variable references in."""
    return marker is True


class CatalogError(ValueError):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def _empty() -> dict:
    return {"schemaVersion": SCHEMA, "revision": 0, "checkedThrough": None, "analyzedAt": None, "workflows": [],
            "changes": {"created": 0, "updated": 0}, "versions": {}, "agentWorkspace": wsm.empty()}


# ---------------------------------------------------------------------------------------------- what readers see
def agent_view(w: dict, resolver: Resolver | None = None) -> dict:
    """A saved workflow as the workflow agents read it: their claims, verified quotes and source addresses. With a
    resolver, only through moments that still exist inside the agent's grant: any other quote is withheld."""
    vis = resolver.visible(cited_refs(w)) if resolver is not None else None

    def seen(item) -> bool:
        return vis is None or live_ref(item) in vis

    def refs(ev):
        return [{k: e.get(k) for k in ("timestamp", "app", "source") if e.get(k)} for e in ev or [] if seen(e)]

    def proc(p: dict) -> dict:
        out = {k: p.get(k) for k in ("kind", "text", "timestamp", "app")}
        if p.get("expired"):
            out["quoteExpired"] = True
        elif seen(p):
            out["quote"] = p.get("quote")
        else:
            out["quoteWithheld"] = QUOTE_WITHHELD
        return out

    return {
        "id": w["id"], "title": w.get("title"), "description": w.get("description"), "trigger": w.get("trigger"), "outcome": w.get("outcome"),
        "userEdits": w.get("userEdits") or {}, "userCorrection": w.get("userCorrection"), "lastReviewedAt": w.get("lastReviewedAt"),
        "needsWorkflowReview": bool(w.get("needsWorkflowReview")), "archived": bool(w.get("archived")),
        "evidenceDeleted": w.get("evidenceDeleted"), "evidenceExpired": w.get("evidenceExpired"),
        "confidence": w.get("confidence"), "people": w.get("people"), "teams": w.get("teams"), "handoffs": w.get("handoffs"),
        "variations": w.get("variations"), "bottlenecks": w.get("bottlenecks"),
        "captureSequence": [{k: e.get(k) for k in ("timestamp", "app")} for e in w.get("captureSequence") or [] if seen(e)],
        "timingRuns": _timing_runs(w.get("timing"), seen), "limitations": w.get("limitations"), "openQuestions": w.get("openQuestions"),
        "quality": w.get("quality"), "apps": w.get("apps"), "evidence": refs(w.get("evidence")),
        "variables": [{k: v.get(k) for k in ("name", "kind", "description")} for v in w.get("variables") or []],
        "stages": [{"name": s.get("name"), "description": s.get("description"), "timingRuns": _timing_runs(s.get("timing"), seen),
                    "apps": s.get("apps"), "confidence": s.get("confidence"), "userEdited": bool(s.get("userEdited")),
                    "evidenceDeleted": bool(s.get("evidenceDeleted")), "evidenceExpired": bool(s.get("evidenceExpired")),
                    "procedure": [proc(p) for p in s.get("procedure") or []],
                    "evidence": refs(s.get("evidence")), "openQuestions": s.get("openQuestions")} for s in w.get("stages") or []],
    }


def _timing_runs(t: dict | None, seen: Callable[[dict], bool]) -> list:
    def side(b: dict) -> dict:
        out = {k: b.get(k) for k in ("timestamp", "app")}
        if b.get("expired"):
            out["quoteExpired"] = True
        elif seen(b):
            out["quote"] = b.get("quote")
        else:
            out["quoteWithheld"] = QUOTE_WITHHELD
        return out

    return [{"start": side(r["start"]), "end": side(r["end"]), "summary": r.get("summary")} for r in (t or {}).get("runs") or []]


def owner_view(w: dict, moments: dict | None) -> dict:
    """A workflow as the owner reads it. Each evidence point is rendered from the index (the moment's text as stored,
    its window title and speaker: the owner's own memory), and only while the moment still exists; a quote whose moment
    is gone is not returned. `moments` maps ref -> Moment for the refs the record cites (None: no index to render from)."""
    w = copy.deepcopy(w)

    def point(e: dict) -> dict | None:
        m = moments.get(e.get("ref"))
        if m is None:
            return None
        out = {k: e[k] for k in EVIDENCE_KEYS if k in e}
        out["detail"] = m.text[:2000]
        if m.window:
            out["window"] = m.window
        if m.speaker:
            out["speaker"] = m.speaker
        return out

    def quote(item: dict) -> None:
        if item.get("quote") and not item.get("expired") and item.get("ref") not in moments:
            item.pop("quote")
            item["sourceUnavailable"] = True

    def timing(t: dict | None) -> None:
        for r in (t or {}).get("runs") or []:
            quote(r["start"])
            quote(r["end"])

    _variables_view(w, moments)
    if moments is None:
        return w
    w["evidence"] = [x for x in (point(e) for e in w.get("evidence") or []) if x]
    if any(e.get("ref") not in moments for e in w.get("captureSequence") or []):
        w["captureSequence"] = []
    timing(w.get("timing"))
    for s in w.get("stages") or []:
        s["evidence"] = [x for x in (point(e) for e in s.get("evidence") or []) if x]
        for p in s.get("procedure") or []:
            quote(p)
        timing(s.get("timing"))
    return w


def _variables_view(w: dict, moments: dict | None) -> None:
    """The owner's variables as the console shows them: where each is used, and no example value whose source moment
    memory no longer holds (`sourceUnavailable`). A suggestion with such an example is not offered."""
    def live(e: dict) -> bool:
        return moments is None or all(s.get("ref") in moments for s in e.get("sources") or [])

    for v in w.get("variables") or []:
        v["uses"] = vm.uses(w, v.get("name") or "")
        for e in v.get("examples") or []:
            if not live(e):
                e.pop("value", None)
                e["sourceUnavailable"] = True
    w["variableSuggestions"] = [s for s in w.get("variableSuggestions") or [] if all(live(e) for e in s.get("examples") or [])]


def workflow_index(w: dict) -> dict:
    """Small routing context for the agents, never a substitute for reading the workflow and its sources."""
    stages = w.get("stages") or []
    dates = sorted(e["timestamp"] for e in [*(w.get("evidence") or []), *(e for s in stages for e in s.get("evidence") or [])]
                   if parse_ts(e.get("timestamp")))
    return {"id": w["id"], "title": w.get("title"), "trigger": w.get("trigger"), "outcome": w.get("outcome"),
            "userCorrection": w.get("userCorrection"), "needsWorkflowReview": bool(w.get("needsWorkflowReview")),
            "evidenceDeleted": w.get("evidenceDeleted"), "evidenceExpired": w.get("evidenceExpired"),
            "quality": w.get("quality"), "openQuestions": w.get("openQuestions"), "lastReviewedAt": w.get("lastReviewedAt"),
            "userEdits": w.get("userEdits") or {}, "archived": bool(w.get("archived")),
            "evidenceCoverage": {"stageCount": len(stages), "stagesWithProcedure": sum(1 for s in stages if quoted(s))},
            "timing": {"runCount": len(((w.get("timing") or {}).get("runs")) or [])},
            "sourceRange": {"first": dates[0], "last": dates[-1]} if dates else None}


def _checked_draft(d: dict, resolver: Resolver | None) -> dict:
    """A draft as an agent reads it back: a proposed quote whose {timestamp, app} names no moment inside the agent's
    grant any more is withheld (the rest of the payload is the agents' own words and addresses)."""
    d = copy.deepcopy(d)
    if resolver is None:
        return d
    for c in _citations(d.get("payload")):
        if c.get("quote") and not resolver.has(c.get("timestamp"), c.get("app")):
            c.pop("quote")
            c["quoteWithheld"] = QUOTE_WITHHELD
    return d


def _citations(v):
    """Every {timestamp, app, ...} object in an agent payload, wherever the agent put it."""
    if isinstance(v, dict):
        if "timestamp" in v and "app" in v:
            yield v
        for x in v.values():
            yield from _citations(x)
    elif isinstance(v, list):
        for x in v:
            yield from _citations(x)


# ---------------------------------------------------------------------------------------------- removing evidence
@dataclass
class Removal:
    """Cited moments that left the index, and why. One instance per Forget or reconcile pass.

    reason    forget | excluded | expired (what triggered the pass; it decides which uncited notes go)
    live      refs that still resolve in the index (None: the index was not consulted)
    span      Forget's range: everything cited inside it is removed, whether or not the index still has it
    expired_before  retention's cutoff: a vanished moment older than this expired; any other vanished moment was removed
    sources   the index, to check draft citations (which carry {timestamp, app}, not refs) after an exclusion
    """

    reason: str
    live: set[str] | None = None
    span: tuple[datetime, datetime] | None = None
    expired_before: datetime | None = None
    sources: Sources | None = None
    doomed: set[str] = field(default_factory=set)  # refs Forget is about to delete (any moment overlapping the span)
    tokens: set[str] = field(default_factory=set)  # identifiers the removed moments and quotes held (distinctive.py)
    _exists: dict = field(default_factory=dict)  # (timestamp, app) -> bool, for one pass

    @property
    def scrubs_prose(self) -> bool:
        """Forget and exclusions take what the prose repeats too; retention keeps the prose."""
        return self.reason in ("forget", "excluded")

    def status(self, item: dict | None) -> str | None:
        """REMOVED, EXPIRED or None (still stands) for one cited item of a saved workflow."""
        if not item:
            return None
        t = parse_ts(item.get("timestamp"))
        if self.span and t is not None and self.span[0] <= t <= self.span[1]:
            return REMOVED
        ref = live_ref(item)
        if ref is not None and ref in self.doomed:
            return REMOVED
        if ref is None or self.live is None or ref in self.live:
            return None
        return EXPIRED if self.expired_before and t is not None and t < self.expired_before else REMOVED

    def citation_gone(self, c: dict) -> bool:
        """A draft's {timestamp, app} citation names a moment this pass removed."""
        t = parse_ts(c.get("timestamp"))
        if t is None:
            return False
        if self.reason == "forget":
            return bool(self.span) and self.span[0] <= t <= self.span[1]
        if self.expired_before and t < self.expired_before:
            return True
        if self.reason != "excluded" or self.sources is None:
            return False
        key = (c.get("timestamp"), str(c.get("app")))
        if key not in self._exists:
            self._exists[key] = self.sources.exists(*key)
        return not self._exists[key]

    def note_gone(self, written: str | None, covers_from: str | None = None) -> bool:
        """An agent's free-text note carries no citations, so it goes whenever it could hold what was removed: written
        at or after a forgotten range began; any note after an exclusion (which has no time bounds); or, for retention,
        a note about a period that has started to expire."""
        if self.reason == "excluded":
            return True
        if self.reason == "forget":
            t = parse_ts(written)
            return t is None or (bool(self.span) and t >= self.span[0])
        t = parse_ts(covers_from) or parse_ts(written)
        return t is not None and self.expired_before is not None and t < self.expired_before


def _scrub(w: dict, rm: Removal) -> dict[str, set]:
    """Take the gone references out of one workflow record. Removed: the item goes (a timing run with a removed end goes
    whole). Expired: evidence points go; procedure items, timing runs and bottlenecks keep their claim and address but
    lose the quote, marked expired. Variable examples and suggestions go whenever a source goes, removed or expired
    (_scrub_variables). Returns the gone refs by status, and under VARIABLES what the variables lost."""
    gone: dict[str, set] = {REMOVED: set(), EXPIRED: set(), VARIABLES: _scrub_variables(w, rm)}
    tallies = [gone]  # the workflow's, and while a stage is scrubbed, that stage's too

    def mark(item: dict) -> str | None:
        st = rm.status(item)
        if st:
            for t in tallies:
                t[st].add(item.get("ref") or item.get("timestamp"))
            if st == REMOVED and rm.scrubs_prose and item.get("quote"):
                rm.tokens |= identifiers([item["quote"]])
        return st

    def expire(item: dict) -> dict:
        out = {k: v for k, v in item.items() if k != "quote"}
        out["expired"] = True
        return out

    def points(items) -> list:
        return [e for e in items or [] if not mark(e)]

    def procedure(items) -> list:
        out = []
        for p in items or []:
            st = mark(p)
            if st != REMOVED:
                out.append(expire(p) if st == EXPIRED else p)
        return out

    def timing(t: dict | None) -> dict | None:
        if not t:
            return t
        runs, dropped = [], False
        for r in t.get("runs") or []:
            st = (mark(r["start"]), mark(r["end"]))
            if REMOVED in st:
                dropped = True
                continue
            runs.append({**r, **{side: expire(r[side]) for side, x in zip(("start", "end"), st) if x == EXPIRED}})
        if not dropped:
            return {**t, "runs": runs}
        if not runs:
            return None
        mins = [(parse_ts(r["end"]["timestamp"]) - parse_ts(r["start"]["timestamp"])).total_seconds() / 60 for r in runs]
        return {**t, "sampleCount": len(runs), "averageMinutes": round(sum(mins) / len(mins), 1), "minMinutes": round(min(mins), 1),
                "maxMinutes": round(max(mins), 1), "runs": runs}

    w["evidence"] = points(w.get("evidence"))
    seq = w.get("captureSequence") or []
    if [e for e in seq if mark(e)]:  # an end-to-end example missing a step is no longer one
        w["captureSequence"] = []
    bottlenecks = []
    for b in w.get("bottlenecks") or []:
        st = mark(b.get("evidence"))
        if st != REMOVED:
            bottlenecks.append({**b, "evidence": expire(b["evidence"])} if st == EXPIRED else b)
    w["bottlenecks"] = bottlenecks
    w["timing"] = timing(w.get("timing"))
    for s in w.get("stages") or []:
        had = bool(stage_refs(s))
        mine: dict[str, set] = {REMOVED: set(), EXPIRED: set()}
        tallies.append(mine)
        s["evidence"] = points(s.get("evidence"))
        s["procedure"] = procedure(s.get("procedure"))
        s["timing"] = timing(s.get("timing"))
        tallies.pop()
        if had and not stage_refs(s):  # stays visible to the owner, marked; never released (release.py)
            s["evidenceDeleted" if mine[REMOVED] else "evidenceExpired"] = True
    return gone


def _scrub_variables(w: dict, rm: Removal) -> set:
    """An example value is captured text: it goes with any moment it came from, expired ones included (it is the
    verbatim memory retention ends). A variable keeps its name and description; a suggestion goes whole. The values of
    removed examples join the tokens the prose check looks for, like removed quotes. Returns what went (ids)."""
    out: set = set()

    def stands(e: dict, owner: str) -> bool:
        sts = [rm.status(x) for x in e.get("sources") or []]
        if not any(sts):
            return True
        out.add(owner)
        if REMOVED in sts and rm.scrubs_prose and isinstance(e.get("value"), str):
            rm.tokens |= identifiers([e["value"]])
        return False

    for v in w.get("variables") or []:
        if v.get("examples"):
            v["examples"] = [e for e in v["examples"] if stands(e, v.get("id"))]
    if w.get("variableSuggestions"):
        w["variableSuggestions"] = [x for x in w["variableSuggestions"] if all([stands(e, x.get("id")) for e in x.get("examples") or []])]
    return out


def _settle(w: dict, gone: dict[str, set], now: datetime, stripped: dict | None = None) -> None:
    """The workflow-level consequences of losing evidence (see the module docstring). `stripped`: what _strip took
    out of the record's text, if anything."""
    removed, expired = gone[REMOVED], gone[EXPIRED]
    if not (removed or expired or stripped):
        return
    stages = w.get("stages") or []
    day = iso(now)[:10]
    if stripped:  # a memoryd note, not the agents': the text lost details, and Maintain should rewrite it
        prev = w.get("textRemoved") or {}
        w["textRemoved"] = {"at": iso(now), "reason": stripped["reason"],
                            "fields": sorted({*(prev.get("fields") or []), *stripped["fields"]}),
                            "renamed": sorted({*(prev.get("renamed") or []), *stripped["renamed"]})}
        w["needsWorkflowReview"] = True
        if stripped["prose"]:
            _limit(w, NOTE_TEXT_REMOVED)
    if removed:
        _tally(w, "evidenceDeleted", len(removed), now)
        _limit(w, f"{NOTE_DELETED}{day}. The steps it supported lost their quotes, and the rest may have been "
                  "written from it: the workflow agents will rewrite it from what remains.")
        if w.get("reviewStatus") == "reviewed":
            w["reviewStatus"] = "unreviewed"
            w["reviewReset"] = {"reason": "evidence_deleted", "note": REVIEW_RESET["evidence_deleted"], "at": iso(now),
                                "revision": w.get("revision")}
        w["needsWorkflowReview"] = True
        for s in stages:  # a deleted moment is not counted as an observation either
            s["observedOccurrences"] = len(s.get("evidence") or [])
            s["observedDays"] = distinct_days(s.get("evidence") or [])
        w["repetitions"] = distinct_days(w.get("evidence") or [])
        w["frequency"] = frequency(w["repetitions"])
    if expired:
        _tally(w, "evidenceExpired", len(expired), now)
        _limit(w, NOTE_EXPIRED)
    w["evidenceStatus"] = "supported-steps" if stages and all(quoted(s) for s in stages) else "candidate"
    notes = tuple(f"{(w.get(k) or {}).get('count', 0)} captured references {what}" for k, what in
                  (("evidenceDeleted", "were deleted"), ("evidenceExpired", "expired under the retention setting")) if w.get(k))
    w["quality"] = quality(stages, w.get("evidence") or [], int(w.get("confidence") or 0), notes)


def _tally(w: dict, key: str, n: int, now: datetime) -> None:
    w[key] = {"count": int((w.get(key) or {}).get("count") or 0) + n, "at": iso(now)}


def _limit(w: dict, note: str) -> None:
    if note not in (w.get("limitations") or []):
        w.setdefault("limitations", []).append(note)


def _own_note(note) -> bool:
    """A limitation memoryd wrote itself (kept when the agents' observations go), not one an agent wrote."""
    return isinstance(note, str) and (note in (NOTE_NO_SEQUENCE, NOTE_ONE_DAY, NOTE_EXPIRED, NOTE_TEXT_REMOVED)
                                      or note.startswith(NOTE_DELETED))


def _quotes(v) -> list[str]:
    """Every verified quote still in a record (procedure items, timing runs, wherever one sits)."""
    if isinstance(v, dict):
        own = [v["quote"]] if isinstance(v.get("quote"), str) and v.get("ref") else []
        return own + [q for k, x in v.items() if k != "quote" for q in _quotes(x)]
    if isinstance(v, list):
        return [q for x in v for q in _quotes(x)]
    return []


def _agent_text(w: dict):
    """Every string in a record that an agent wrote and the owner has not since made their own (text the owner only put
    variable references in is still the agents'; the references themselves are the owner's and are left out)."""
    names = {v.get("name") for v in w.get("variables") or []}
    for t in _agent_strings(w):
        yield vm.unreferenced(t, names) if isinstance(t, str) else t


def _agent_strings(w: dict):
    owner = w.get("userEdits") or {}
    for f in TEXT_FIELDS:
        if not _owners(owner.get(f)):
            yield w.get(f)
    for k in ("people", "teams", *UNCITED_LISTS):
        yield from w.get(k) or []
    yield from (x for x in w.get("limitations") or [] if not _own_note(x))
    for b in w.get("bottlenecks") or []:
        yield from (b.get(k) for k in ("label", "detail", "controlReason"))
    for t in (w.get("timing"), *(s.get("timing") for s in w.get("stages") or [])):
        yield from (r.get("summary") for r in (t or {}).get("runs") or [])
    for s in w.get("stages") or []:
        if not _owners(s.get("userEdited")):
            yield s.get("name")
            yield s.get("description")
        yield from (q for q in s.get("openQuestions") or [] if q != NOTE_NO_PROCEDURE)
        yield from (p.get("text") for p in s.get("procedure") or [] if not _owners(p.get("userEdited")))


def _strip(w: dict, rm: Removal, lost: bool, standing: Callable[[set[str]], set[str]]) -> dict | None:
    """Take what the agents' text repeats from removed moments out of one record (see the module docstring).

    `lost`: the record lost a cited moment, so its uncited observations go whole. `standing(tokens)`: the tokens memory
    still holds after the removal. Returns what changed (field paths, no content) or None.
    """
    if not rm.scrubs_prose:
        return None
    fields: set[str] = set()
    renamed: list[str] = []
    stages = w.get("stages") or []

    def keep(items, ok) -> list:
        return [x for x in items or [] if ok(x)]

    if lost:
        for k in UNCITED_LISTS:
            if w.get(k):
                w[k] = []
                fields.add(k)
        mine = keep(w.get("limitations"), _own_note)
        if mine != (w.get("limitations") or []):
            w["limitations"] = mine
            fields.add("limitations")
        for i, s in enumerate(stages):
            mine = keep(s.get("openQuestions"), lambda q: q == NOTE_NO_PROCEDURE)
            if mine != (s.get("openQuestions") or []):
                s["openQuestions"] = mine
                fields.add(f"stages[{i}].openQuestions")
    names = {v.get("name") for v in w.get("variables") or []}

    def holding(texts) -> set[str]:
        return set().union(*(found(t, rm.tokens) for t in texts if isinstance(t, str))) if rm.tokens else set()

    prose = holding(_agent_text(w))
    hits = prose | holding(vm.strings(w))
    gone = hits - standing(hits) if hits else set()
    if gone:
        owner = w.get("userEdits") or {}

        def bad(text) -> bool:
            return bool(found(vm.unreferenced(text, names), gone)) if isinstance(text, str) else False

        def prune(where: dict, key: str, path: str, protected=lambda x: False, text=lambda x: x) -> None:
            items = where.get(key) or []
            left = [x for x in items if protected(x) or not bad(text(x))]
            if len(left) != len(items):
                where[key] = left
                fields.add(path)

        if not _owners(owner.get("title")) and bad(w.get("title")) and w.get("title") != PLACEHOLDER_TITLE:
            w["title"] = PLACEHOLDER_TITLE
            renamed.append("title")
        for f in ("description", "trigger", "outcome"):
            if not _owners(owner.get(f)) and bad(w.get(f)):
                w[f] = ""
                fields.add(f)
        for k in ("people", "teams", *UNCITED_LISTS):
            prune(w, k, k)
        prune(w, "limitations", "limitations", _own_note)
        left = [b for b in w.get("bottlenecks") or [] if not any(bad(b.get(k)) for k in ("label", "detail", "controlReason"))]
        if len(left) != len(w.get("bottlenecks") or []):
            w["bottlenecks"] = left
            fields.add("bottlenecks")
        for path, t in (("timing", w.get("timing")), *((f"stages[{i}].timing", s.get("timing")) for i, s in enumerate(stages))):
            for r in (t or {}).get("runs") or []:
                if bad(r.get("summary")):
                    r["summary"] = ""
                    fields.add(path)
        for i, s in enumerate(stages):
            if not _owners(s.get("userEdited")):
                if bad(s.get("name")) and s["name"] != f"Step {i + 1}":
                    old, s["name"] = s["name"], f"Step {i + 1}"
                    renamed.append(f"stages[{i}].name")
                    for b in w.get("bottlenecks") or []:
                        if b.get("stage") == old:
                            b["stage"] = s["name"]
                if bad(s.get("description")):
                    s["description"] = ""
                    fields.add(f"stages[{i}].description")
            prune(s, "openQuestions", f"stages[{i}].openQuestions", lambda q: q == NOTE_NO_PROCEDURE)
            prune(s, "procedure", f"stages[{i}].procedure", lambda d: _owners(d.get("userEdited")), lambda d: d.get("text"))
        for v in w.get("variables") or []:  # the owner's name and description stay; an example repeating the detail goes
            left = [e for e in v.get("examples") or [] if not bad(e.get("value"))]
            if len(left) != len(v.get("examples") or []):
                v["examples"] = left
                fields.add("variables")
        left = [x for x in w.get("variableSuggestions") or []
                if not (bad(x.get("name")) or bad(x.get("description")) or any(bad(e.get("value")) for e in x.get("examples") or []))]
        if len(left) != len(w.get("variableSuggestions") or []):
            w["variableSuggestions"] = left
            fields.add("variableSuggestions")
        if any(bad(x) for x in w.get("dismissedVariables") or []):  # memory only: never shown, so not reported
            w["dismissedVariables"] = [x for x in w["dismissedVariables"] if not bad(x)]
    if not (fields or renamed):
        return None
    return {"reason": rm.reason, "fields": sorted(fields), "renamed": renamed, "prose": bool(gone & prose)}


# ---------------------------------------------------------------------------------------------- the owner's own words
def _owner_strings(w: dict):
    """(field path, text) for every string in one record that the owner typed: their edited fields, steps and details,
    their notes and answers (userCorrection, where an applied assistant proposal's learning lands too), the review note,
    and their variables' names and descriptions. Forget never changes these; it can only point them out."""
    owner = w.get("userEdits") or {}
    names = {v.get("name") for v in w.get("variables") or []}

    def text(t):
        return vm.unreferenced(t, names) if isinstance(t, str) else None

    for f in TEXT_FIELDS:
        if _owners(owner.get(f)):
            yield f, text(w.get(f))
    for i, s in enumerate(w.get("stages") or []):
        if _owners(s.get("userEdited")):
            yield f"stages[{i}].name", text(s.get("name"))
            yield f"stages[{i}].description", text(s.get("description"))
        for j, p in enumerate(s.get("procedure") or []):
            if _owners(p.get("userEdited")):
                yield f"stages[{i}].procedure[{j}]", text(p.get("text"))
    yield "userCorrection", w.get("userCorrection")
    yield "reviewNote", w.get("reviewNote")
    for i, v in enumerate(w.get("variables") or []):
        yield f"variables[{i}].name", v.get("name")
        yield f"variables[{i}].description", v.get("description")


def _owner_places(cat: dict, profile: dict, stars: list[dict], extra: list[dict]) -> list[dict]:
    """Every place the owner typed text, as {where, id, title, field, version, text}: workflows (current records, then
    saved versions, `version` their revision), the profile, star notes, then `extra` (other stores' owner text)."""
    out: list[dict] = []
    titles = {w["id"]: w.get("title") for w in cat.get("workflows") or []}
    for w in cat.get("workflows") or []:
        out += [{"where": "workflow", "id": w["id"], "title": w.get("title"), "field": f, "version": None, "text": t}
                for f, t in _owner_strings(w) if t]
    for wid, snaps in (cat.get("versions") or {}).items():
        for v in snaps:
            out += [{"where": "workflow", "id": wid, "title": titles.get(wid, v["workflow"].get("title")), "field": f,
                     "version": v.get("revision"), "text": t} for f, t in _owner_strings(v["workflow"]) if t]
    if (profile or {}).get("about"):
        out.append({"where": "profile", "id": None, "title": None, "field": "about", "version": None, "text": profile["about"]})
    out += [{"where": "star", "id": s.get("id"), "title": None, "field": "note", "version": None, "text": s["note"], "at": s.get("start")}
            for s in stars if s.get("note")]
    out += [{"version": None, **p} for p in extra if isinstance(p.get("text"), str) and p["text"]]
    return out


MAX_DETAILS = 5


def _details(text: str, gone: set[str]) -> list[str]:
    """The tokens of `text` that hold one of `gone`, as the owner wrote them (case kept), each once."""
    out: list[str] = []
    for m in TOKEN.finditer(text or ""):
        tok = m.group(0).rstrip(".-")
        if tok not in out and found(tok, gone):
            out.append(tok)
    return out


def owner_words(places: list[dict], gone: set[str]) -> list[dict]:
    """The places whose owner-typed text still holds a detail only the forgotten moments held. One entry per (where,
    id, field): `current` when the live text holds it, `versions` the saved versions that do, `details` at most
    MAX_DETAILS of the tokens as written. The owner removes them by hand; memoryd never rewrites the owner's words."""
    if not gone:
        return []
    out: dict[tuple, dict] = {}
    for p in places:
        details = _details(p["text"], gone)
        if not details:
            continue
        e = out.setdefault((p["where"], p["id"], p["field"]), {"where": p["where"], "id": p["id"], "title": p["title"],
                                                               "field": p["field"], "current": False, "versions": [], "details": []})
        if p.get("at"):  # a star's start, so the console can open its day
            e["at"] = p["at"]
        if p["version"] is None:
            e["current"] = True
        elif p["version"] not in e["versions"]:
            e["versions"].append(p["version"])
        e["details"] += [d for d in details if d not in e["details"]][:MAX_DETAILS - len(e["details"])]
    return list(out.values())


def _scrub_workspace(ws: dict, rm: Removal, standing: Callable[[set[str]], set[str]] | None = None) -> tuple[int, int]:
    """Drafts citing removed moments, or repeating what only they said (_repeats), lose their payload (an open one is
    closed), with the notes on them. Uncited notes go whenever they could hold what was removed (Removal.note_gone).
    `standing`: as for _strip. Returns (drafts, notes) changed."""
    cycle = ws.get("cycle") or {}
    since = cycle.get("start")
    drafts = notes = 0
    for d in (ws.get("drafts") or {}).values():
        payload = d.get("payload")
        hit = (any(rm.citation_gone(c) for c in _citations(payload)) or (rm.reason == "forget" and _mentions(payload, rm))
               or _repeats(payload, rm, standing))
        if hit:
            if d.get("status") == "open":  # an open draft cannot continue without its evidence
                d["status"] = "rejected"
            if d.get("status") == "rejected":
                d["decision"] = "Evidence in this draft was deleted."
            d["payload"] = {}  # a finished draft keeps its receipt, never the deleted sources
            drafts += 1
        for h in d.get("history") or []:
            if h.get("note") != NOTE_REMOVED and (hit or rm.note_gone(h.get("at"), since)):
                h["note"] = NOTE_REMOVED
                notes += 1
        for r in d.get("rejections") or []:
            if r.get("reason") != NOTE_REMOVED and (hit or rm.note_gone(r.get("at"), since)):
                r["reason"] = NOTE_REMOVED
                notes += 1
        last = ((d.get("history") or [{}])[-1]).get("at")
        if d.get("decision") and not hit and d["decision"] != NOTE_REMOVED and rm.note_gone(last, since):
            d["decision"] = NOTE_REMOVED
            notes += 1
    research = ws.get("researchNotes") or {}
    for task in [t for t, n in research.items() if rm.note_gone(n.get("through"), n.get("from"))]:
        del research[task]
        notes += 1
    if cycle.get("notes") and rm.note_gone(cycle.get("completedAt") or cycle.get("end"), since):
        cycle["notes"] = {}
        notes += 1
    checkpoints = cycle.get("checkpoints") or {}
    for task in [t for t, c in checkpoints.items() if rm.note_gone(c.get("savedAt"), since)]:
        del checkpoints[task]
        notes += 1
    for r in (ws.get("receipts") or {}).values():
        if r.get("note") and rm.note_gone(r.get("savedAt"), since):
            r.pop("note")
            notes += 1
    return drafts, notes


def _prose(v):
    """Every string in a draft payload except its addresses and quotes (timestamp, app, ref, quote)."""
    if isinstance(v, dict):
        for k, x in v.items():
            if k not in ("timestamp", "app", "ref", "quote"):
                yield from _prose(x)
    elif isinstance(v, list):
        for x in v:
            yield from _prose(x)
    elif isinstance(v, str):
        yield v


def _repeats(payload, rm: Removal, standing: Callable[[set[str]], set[str]] | None) -> bool:
    """A draft's text repeats a specific only the removed moments held (the same test as _strip)."""
    if not (payload and rm.scrubs_prose and rm.tokens):
        return False
    hits = set().union(*(found(t, rm.tokens) for t in _prose(payload)))
    return bool(hits - (standing(hits) if standing is not None else set()))


def _mentions(value, rm: Removal) -> bool:
    """Any timestamp inside the forgotten range, anywhere in a draft (agents put sources in notes and odd places too)."""
    if isinstance(value, dict):
        return any(_mentions(v, rm) for v in value.values())
    if isinstance(value, list):
        return any(_mentions(v, rm) for v in value)
    if not (isinstance(value, str) and len(value) >= 19 and value[4] == "-"):
        return False
    t = parse_ts(value)
    return t is not None and bool(rm.span) and rm.span[0] <= t <= rm.span[1]


def _migrate(data: dict) -> bool:
    """Schema 1 kept each moment's excerpt, window title and speaker in every evidence point. Strip them everywhere
    (workflows and saved versions). True when the data changed."""
    changed = data.get("schemaVersion") != SCHEMA

    def refs_only(items) -> list:
        nonlocal changed
        out = []
        for e in items or []:
            slim = {k: e[k] for k in (*EVIDENCE_KEYS, "expired") if k in e}
            changed = changed or slim != e
            out.append(slim)
        return out

    records = [*(data.get("workflows") or []), *(v.get("workflow") or {} for vs in (data.get("versions") or {}).values() for v in vs)]
    for w in records:
        w["evidence"] = refs_only(w.get("evidence"))
        for s in w.get("stages") or []:
            s["evidence"] = refs_only(s.get("evidence"))
    data["schemaVersion"] = SCHEMA
    return changed


def _stat(path: Path) -> tuple | None:
    try:
        st = os.stat(path)
    except OSError:
        return None
    return st.st_mtime_ns, st.st_size, st.st_ino


# ---------------------------------------------------------------------------------------------- the store
class WorkflowCatalog:
    def __init__(self, directory: Path, clock: Callable[[], datetime], sources: Sources | None = None,
                 on_change: Callable[[dict], None] | None = None):
        self.dir = secure_dir(directory)
        self.path = self.dir / "catalog.json"
        self.backup = self.dir / "catalog.backup.json"
        self.stars_path = self.dir / "stars.json"
        self.profile_path = self.dir / "profile.json"
        self.clock = clock
        self.sources = sources  # the index, to render and re-validate references (None in a bare catalog)
        self.on_change = on_change  # told after every saved change (memoryd publishes a "catalog" event)
        # Other stores' text the owner typed (an edited automation prompt), as {where, id, title, field, text}: Forget
        # points out the details in it that only the forgotten moments held (owner_words). Set by the runtime.
        self.owner_texts: Callable[[], list[dict]] | None = None
        self.lock = threading.RLock()
        self._cache: tuple | None = None  # (stat of catalog.json, parsed catalog, the bytes it was parsed from)
        self.loads = 0  # how often the file was parsed (polling must not re-parse an unchanged catalog)
        self._migrate_files()

    # ------------------------------------------------------------------ storage
    def _migrate_files(self) -> None:
        """Bring an older catalog and its backup to the current shape on load, leaving no old copy on disk."""
        for stray in (self.dir / "catalog.tmp", self.dir / "catalog.backup.tmp"):  # the old writer's temporary files
            stray.unlink(missing_ok=True)
        for path in (self.path, self.backup):
            try:
                data = json.loads(path.read_bytes())
            except (OSError, ValueError):
                continue
            if isinstance(data, dict) and _migrate(data):
                write_atomic(path, json.dumps(data, ensure_ascii=False, separators=(",", ":")))

    def read(self) -> dict:
        """The catalog, parsed once per change of the file. Shared between readers: never modify it (writers copy it)."""
        with self.lock:
            key = _stat(self.path)
            if self._cache is None or self._cache[0] != key:
                data, raw = self._load()
                self._cache = (key, data, raw)
            return self._cache[1]

    def _load(self) -> tuple[dict, bytes | None]:
        """The main file, or the backup when the main file is unreadable (a torn or damaged write)."""
        self.loads += 1
        for path in (self.path, self.backup):
            try:
                raw = path.read_bytes()
                data = json.loads(raw)
            except (OSError, ValueError):
                continue
            if isinstance(data, dict):
                for k, v in _empty().items():
                    data.setdefault(k, v)
                return data, raw
        return _empty(), None

    def _mutable(self) -> dict:
        return copy.deepcopy(self.read())

    def _write(self, nxt: dict, *, scrub: bool = False, notify: bool = True) -> None:
        """Save `nxt`. The backup becomes the previous version, byte for byte (no second serialisation); after a removal
        (`scrub`) it becomes the new version too, so it never keeps what was removed."""
        body = json.dumps(nxt, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        if len(body) > MAX_BYTES:
            raise CatalogError("Workflow catalog exceeds the local storage limit. No changes were saved.", 413)
        if scrub:
            write_atomic(self.path, body)
            write_atomic(self.backup, body)
        else:
            self.read()
            previous = self._cache[2] if self._cache else None
            if previous is not None:
                write_atomic(self.backup, previous)
            write_atomic(self.path, body)
        self._cache = (_stat(self.path), nxt, body)
        if notify and self.on_change is not None:
            try:
                self.on_change(nxt)
            except Exception:  # noqa: BLE001 - a listener never undoes a saved change
                pass

    def reset(self) -> None:
        with self.lock:
            for p in (self.path, self.backup, self.stars_path):
                p.unlink(missing_ok=True)
            self._cache = None
        if self.on_change is not None:
            try:
                self.on_change(_empty())
            except Exception:  # noqa: BLE001
                pass

    def live(self, w: dict) -> dict | None:
        """The moments a record cites (its variables' sources included) that still exist (None without an index)."""
        return self.sources.moments(cited_refs(w) | vm.refs(w)) if self.sources is not None else None

    def owner_record(self, w: dict) -> dict:
        return owner_view(w, self.live(w))

    # ------------------------------------------------------------------ the agents' workspace
    def workspace(self) -> dict:
        return wsm.state(self.read())

    def agent_state(self, task: str) -> dict:
        cat = self.read()
        ws = wsm.state(cat)
        now = self.clock()
        return {"ready": wsm.ready(ws, task, now), "canFinish": wsm.can_finish(ws), "workspace": ws, "catalogRevision": cat["revision"],
                "receiptRevision": ((ws.get("receipts") or {}).get(task) or {}).get("revision", 0)}

    def context(self, task: str, draft_id: str | None = None, workflow_id: str | None = None,
                resolver: Resolver | None = None) -> dict:
        """What an agent reads. With `resolver` (the agent's own grant), every stored quote is re-checked first: one
        whose moment is gone or outside that grant is withheld."""
        cat = self.read()
        ws = wsm.state(cat)
        now = self.clock()
        cycle = ws.get("cycle")
        history_start = iso(now - timedelta(days=90))
        contract = {"outputContract": OUTPUT_CONTRACT,
                    "publicationShape": "Publish one workflow object matching outputContract. Do not wrap it in a catalog or workflows array."}
        if draft_id:
            d = (ws.get("drafts") or {}).get(draft_id)
            if d is None:
                raise CatalogError(self._missing_draft(ws, task, draft_id), 404)
            return {"revision": wsm.revision(ws), "catalogRevision": cat["revision"], "cycle": cycle, "draft": _checked_draft(d, resolver),
                    "evidenceStatus": "These are an agent's proposed quotations, not original memory results. Independently read the "
                                      "sources with the memory tools before publishing.", **contract}
        if workflow_id:
            w = next((w for w in cat["workflows"] if w["id"] == workflow_id), None)
            if w is None:
                raise CatalogError("Workflow not found", 404)
            return {"revision": wsm.revision(ws), "catalogRevision": cat["revision"], "cycle": cycle, "historyStart": history_start,
                    "workflow": agent_view(w, resolver), **contract}
        return {
            "task": task, "ready": wsm.ready(ws, task, now), "canFinish": wsm.can_finish(ws), "revision": wsm.revision(ws),
            "catalogRevision": cat["revision"], "historyStart": history_start, "checkedThrough": cat.get("checkedThrough"),
            "cycle": cycle and {k: cycle.get(k) for k in ("id", "status", "start", "end", "finished", "changes", "checkpoints")},
            "drafts": [{"id": d["id"], "status": d["status"], "assignee": d.get("assignee"), "version": d.get("version"),
                        "title": (d.get("payload") or {}).get("title") or (d.get("payload") or {}).get("name"),
                        "question": (d.get("history") or [{}])[-1].get("note"),
                        "lastRejectedPublication": ((d.get("rejections") or [None])[-1] or {}).get("reason")}
                       for d in (ws.get("drafts") or {}).values()],
            "workflows": [workflow_index(w) for w in cat["workflows"]],
            "researchNotes": ws.get("researchNotes") or {},
            "profile": self.profile(),
            "observedAt": iso(now),
            "next": 'Read a draft with {"action":"context","draft_id":"exact-id"}, or a saved workflow with {"action":"context",'
                    '"workflow_id":"exact-id"}. These return the full record and outputContract. Do not reconstruct unseen payloads from this index.',
        }

    @staticmethod
    def _missing_draft(ws: dict, task: str, draft_id) -> str:
        mine = [{"id": d["id"], "title": (d.get("payload") or {}).get("title")} for d in (ws.get("drafts") or {}).values()
                if d.get("status") == "open" and d.get("assignee") == task]
        return (f"Draft {json.dumps(draft_id)} not found. Copy an exact id from these open drafts assigned to you; do not guess or modify "
                f"identifiers: {json.dumps(mine)}. No changes were saved.")

    def remaining(self, task: str) -> dict:
        cat = self.read()
        ws = wsm.state(cat)
        return {"revision": wsm.revision(ws), "catalogRevision": cat["revision"], "cycleStatus": (ws.get("cycle") or {}).get("status"),
                "canFinish": wsm.can_finish(ws),
                "openDrafts": [{"id": d["id"], "assignee": d.get("assignee"), "title": (d.get("payload") or {}).get("title")}
                               for d in (ws.get("drafts") or {}).values() if d.get("status") == "open"]}

    def start(self, task: str) -> dict:
        if task != wsm.DISCOVER:
            raise CatalogError("Only Discover starts or resumes a cycle.", 403)
        with self.lock:
            cat = self._mutable()
            ws = wsm.state(cat)
            wsm.start(ws, cat, self.clock())
            cat["agentWorkspace"] = ws
            self._write(cat)
        return {"revision": wsm.revision(ws), "cycle": ws["cycle"], "saved": True}

    def pause(self) -> bool:
        with self.lock:
            cat = self._mutable()
            ws = wsm.state(cat)
            changed = wsm.pause(ws, self.clock())
            if changed:
                cat["agentWorkspace"] = ws
                self._write(cat)
        return changed

    def apply(self, task: str, change: wsm.Change) -> dict:
        with self.lock:
            cat = self._mutable()
            ws = wsm.state(cat)
            if change.draft_id and change.action in ("handoff", "reject") and change.draft_id not in (ws.get("drafts") or {}):
                raise CatalogError(self._missing_draft(ws, task, change.draft_id), 404)
            try:
                out = wsm.apply(ws, task, change, self.clock())
            except wsm.WorkspaceError as e:
                raise CatalogError(str(e), 409 if "revision" in str(e).lower() else 400) from e
            cat["agentWorkspace"] = ws
            self._write(cat)
        return out

    def publish(self, draft_id: str, expected_revision: int, catalog_revision: int, note: str, resolver: Resolver,
                payload: dict | None = None) -> dict:
        """Review publishes one draft: verify every citation, keep the reviewed procedure intact, save atomically."""
        if not (note or "").strip():
            raise CatalogError("Explain the review decision.")
        with self.lock:
            cat = self._mutable()
            ws = wsm.state(cat)
            try:
                wsm.check_publish(ws, expected_revision, draft_id)
            except wsm.WorkspaceError as e:
                raise CatalogError(str(e), 409) from e
            d = ws["drafts"][draft_id]
            if d.get("status") == "published":
                return d["receipt"]
            if cat["revision"] != catalog_revision:
                raise CatalogError("Catalog changed. Read context again.", 409)
            try:
                body = wsm.publication_payload(ws, draft_id, payload)
                normalized = normalize_workflow(body, resolver)
                wsm.validate_publication(body, normalized)
                through = ws["cycle"]["end"]
                nxt = reconcile(cat, [normalized], through, by="review", now=self.clock())
            except (EvidenceError, wsm.WorkspaceError, CatalogError) as e:
                wsm.record_rejected_publication(ws, draft_id, str(e), self.clock())
                cat["agentWorkspace"] = ws
                self._write(cat)
                raise CatalogError(str(e), 422) from e
            wid = nxt.pop("_ids")[0]
            suggested = nxt.pop("_suggested")[0]
            receipt = {"revision": nxt["revision"], "changes": nxt["changes"], "checkedThrough": nxt["checkedThrough"], "workflowId": wid,
                       "verifiedReferences": resolver.reads}
            if suggested is not None:  # only a payload with `variables` gets this, so an agent that sends none sees no change
                receipt["variableSuggestions"] = suggested
            ws = wsm.state(nxt)
            d = ws["drafts"][draft_id]
            d["history"].append({"agent": wsm.REVIEW, "note": note, "revision": wsm.revision(ws) + 1, "to": None, "at": iso(self.clock())})
            wsm.published(ws, draft_id, body, receipt, self.clock())
            nxt["agentWorkspace"] = ws
            self._write(nxt)
        return receipt

    def finish_review(self, expected_revision: int, catalog_revision: int, note: str) -> dict:
        if not (note or "").strip():
            raise CatalogError("Explain the review decision.")
        with self.lock:
            cat = self._mutable()
            ws = wsm.state(cat)
            try:
                wsm.check_publish(ws, expected_revision, None)
            except wsm.WorkspaceError as e:
                raise CatalogError(str(e), 409) from e
            if cat["revision"] != catalog_revision:
                raise CatalogError("Catalog changed. Read context again.", 409)
            through = ws["cycle"]["end"]
            nxt = reconcile(cat, [], through, by="review", now=self.clock())
            nxt.pop("_ids")
            nxt.pop("_suggested")
            ws = wsm.state(nxt)
            ws["cycle"].setdefault("notes", {})[wsm.REVIEW] = note
            receipt = {"revision": nxt["revision"], "changes": ws["cycle"].get("changes"), "checkedThrough": through}
            wsm.published(ws, None, None, receipt, self.clock())
            nxt["agentWorkspace"] = ws
            self._write(nxt)
        return receipt

    # ------------------------------------------------------------------ the owner
    def workflows(self) -> list[dict]:
        return self.read()["workflows"]

    def get(self, wid: str) -> dict | None:
        return next((w for w in self.workflows() if w["id"] == wid), None)

    def versions(self, wid: str) -> list[dict]:
        return list(reversed(self.read()["versions"].get(wid) or []))

    def edit(self, wid: str, body: dict) -> dict:
        """The owner edits a workflow. Edited fields are theirs: agents never overwrite them. The owner's own edits never
        change the review status; setting one clears the "changed since your review" note."""
        with self.lock:
            cat = self._mutable()
            w = next((w for w in cat["workflows"] if w["id"] == wid), None)
            if w is None:
                raise CatalogError("Workflow not found", 404)
            if body.get("expected_revision") != w.get("revision"):
                raise CatalogError("This workflow changed. Reload it before editing.", 409)
            before = copy.deepcopy(w)
            now = self.clock()
            if body.get("restore_revision") is not None:
                snap = next((v for v in cat["versions"].get(wid) or [] if v["revision"] == body["restore_revision"]), None)
                if snap is None:
                    raise CatalogError("That version is no longer kept.", 404)
                restored = copy.deepcopy(snap["workflow"])
                for k in ("id", "createdAt", "userCorrection", "variableSuggestions", "dismissedVariables"):
                    restored[k] = w.get(k)  # the variables come back with the text that uses them; decisions on suggestions stay
                w.clear()
                w.update(restored)
                w["restoredFrom"] = body["restore_revision"]
            edits = dict(w.get("userEdits") or {})
            for f in TEXT_FIELDS:
                if f in body and isinstance(body[f], str):
                    v = body[f].strip()[:8000]
                    if not v and f == "title":
                        raise CatalogError("A workflow needs a title.")
                    if v != (w.get(f) or ""):
                        w[f] = v
                        edits[f] = True
            if isinstance(body.get("stages"), list):
                self._edit_stages(w, body["stages"], edits)
            if "archived" in body:
                w["archived"] = bool(body["archived"])
            if body.get("review_status") in REVIEW_STATUSES:
                w["reviewStatus"] = body["review_status"]
                w.pop("reviewReset", None)
            if isinstance(body.get("review_note"), str):
                w["reviewNote"] = body["review_note"].strip()[:4000]
            if "frame_layout" in body:  # the owner's frame order: references only (workflows/frame_layout.py)
                try:
                    layout = frames.clean(body["frame_layout"], frames.frame_refs(w))
                except frames.LayoutError as e:
                    raise CatalogError(str(e)) from e
                w.pop(frames.KEY, None)
                if layout is not None:
                    w[frames.KEY] = layout
            if w == before:
                return w
            w["userEdits"] = edits
            w["userEditedAt"] = iso(now)
            _push_version(cat, before, "owner", now)
            w["revision"] = int(before.get("revision") or 0) + 1
            cat["revision"] += 1
            self._write(cat)
        return w

    @staticmethod
    def _edit_stages(w: dict, stages: list, edits: dict) -> None:
        old = w.get("stages") or []
        moved: dict[str, str | None] = {}  # old field path -> new one (None: removed), for the variables' examples
        for i, s in enumerate(old):
            moved.update({f"stages[{i}].name": None, f"stages[{i}].description": None,
                          **{f"stages[{i}].procedure[{j}]": None for j, _ in enumerate(s.get("procedure") or [])}})
        if len(stages) > 100:
            raise CatalogError("At most 100 steps.")
        new, structural = [], len(stages) != len(old)
        for i, s in enumerate(stages):
            if not isinstance(s, dict) or not str(s.get("name") or "").strip():
                raise CatalogError(f"Step {i + 1} needs a name.")
            src = s.get("source_index")
            if isinstance(src, int) and 0 <= src < len(old):
                moved.update({f"stages[{src}].name": f"stages[{i}].name", f"stages[{src}].description": f"stages[{i}].description"})
            base = copy.deepcopy(old[src]) if isinstance(src, int) and 0 <= src < len(old) else {
                "timing": None, "procedure": [], "openQuestions": [], "apps": [], "confidence": 0, "observedOccurrences": 0,
                "observedDays": 0, "evidence": []}
            structural = structural or src != i
            base["name"] = str(s["name"]).strip()[:200]
            base["description"] = str(s.get("description") or "").strip()[:8000]
            if isinstance(s.get("procedure"), list):
                old_proc = base.get("procedure") or []
                proc = []
                if len(s["procedure"]) > 100:
                    raise CatalogError("At most 100 details per step.")
                for j, b in enumerate(s["procedure"]):
                    if not isinstance(b, dict) or b.get("kind") not in ("action", "input", "output", "decision", "check"):
                        raise CatalogError("Each detail needs a kind: action, input, output, decision or check.")
                    text = str(b.get("text") or "").strip()[:8000]
                    if not text:
                        continue
                    k = b.get("source_index")
                    if isinstance(src, int) and 0 <= src < len(old) and isinstance(k, int) and 0 <= k < len(old_proc):
                        moved[f"stages[{src}].procedure[{k}]"] = f"stages[{i}].procedure[{len(proc)}]"
                    item = copy.deepcopy(old_proc[k]) if isinstance(k, int) and 0 <= k < len(old_proc) else {}
                    structural = structural or k != j
                    if item.get("text") != text or item.get("kind") != b["kind"]:
                        item["userEdited"] = True
                    item.update(kind=b["kind"], text=text)
                    proc.append(item)
                base["procedure"] = proc
            elif isinstance(src, int) and 0 <= src < len(old):
                moved.update({f"stages[{src}].procedure[{k}]": f"stages[{i}].procedure[{k}]" for k, _ in enumerate(base.get("procedure") or [])})
            base["userEdited"] = True
            new.append(base)
        renamed = {o.get("name"): n["name"] for o, n in zip([old[s["source_index"]] if isinstance(s.get("source_index"), int)
                                                              and 0 <= s["source_index"] < len(old) else {} for s in stages], new)}
        w["bottlenecks"] = [{**b, "stage": renamed[b["stage"]]} for b in w.get("bottlenecks") or [] if b.get("stage") in renamed]
        w["stages"] = new
        vm.Change(w).remap({k: v for k, v in moved.items() if k != v})
        edits["stages"] = True
        if structural:  # the evidence no longer describes this structure: claims drop back to a candidate
            w["evidenceStatus"] = "candidate"
            w["timing"] = None
            w["captureSequence"] = []

    # ------------------------------------------------------------------ variables (the owner's alone)
    VARIABLE_ACTIONS = ("create", "update", "add_example", "remove_example", "apply", "delete", "accept", "dismiss")

    def variable(self, wid: str, body: dict) -> dict:
        """One owner operation on a workflow's variables (see variables.py and docs/control-api.md). Like any owner
        edit: a stale `expected_revision` is refused, the previous version is kept, the review status never changes,
        and the fields that gained or lost a reference become the owner's (marked VARIABLES) so agents keep off them."""
        action = body.get("action")
        if action not in self.VARIABLE_ACTIONS:
            raise CatalogError(f"action must be one of {', '.join(self.VARIABLE_ACTIONS)}")
        with self.lock:
            cat = self._mutable()
            w = next((w for w in cat["workflows"] if w["id"] == wid), None)
            if w is None:
                raise CatalogError("Workflow not found", 404)
            if body.get("expected_revision") != w.get("revision"):
                raise CatalogError("This workflow changed. Reload it before editing.", 409)
            before = copy.deepcopy(w)
            ch = vm.Change(w)
            try:
                getattr(self, f"_variable_{action}")(w, ch, body)
                vm.validate(w.get("variables") or [])
            except vm.VariableError as e:
                raise CatalogError(str(e)) from e
            taken = {str(v.get("name")).lower() for v in w.get("variables") or []}
            if w.get("variableSuggestions"):  # a suggestion the owner already has under that name is not offered again
                w["variableSuggestions"] = [x for x in w["variableSuggestions"] if str(x.get("name")).lower() not in taken]
            if w == before:
                return w
            now = self.clock()
            edits = dict(w.get("userEdits") or {})
            _mark_owner(w, ch.touched, edits)
            w["userEdits"] = edits
            w["userEditedAt"] = iso(now)
            _push_version(cat, before, "owner", now)
            w["revision"] = int(before.get("revision") or 0) + 1
            cat["revision"] += 1
            self._write(cat)
        return w

    def _example(self, w: dict, ch: vm.Change, v: dict, body: dict) -> None:
        """A value the owner selected in one field becomes an example of `v`, and its references there (and, with
        `everywhere`, in every field of the workflow)."""
        field, value = body.get("field"), str(body.get("value") or "").strip()
        text = vm.get_text(w, field) if isinstance(field, str) else None
        if text is None:
            raise vm.VariableError("That place is no longer in this workflow. Reload it and select the value again.")
        if not value or len(value) > vm.VALUE_CHARS or "{" in value or "}" in value:
            raise vm.VariableError(f"Select 1 to {vm.VALUE_CHARS} characters of plain text, not a variable.")
        if len(v.get("examples") or []) >= vm.MAX_EXAMPLES:
            raise vm.VariableError(f"A variable keeps at most {vm.MAX_EXAMPLES} examples. Remove one first.")
        step = vm.step_of(field)
        cited = stage_refs(w["stages"][step]) if step is not None else cited_refs(w)
        sources, quoted = vm.sources_for(w, field, value, cited)
        ex = {"value": value, "field": field, "sources": sources, "appliedIn": [], **({} if quoted else {"unquoted": True})}
        if not ch.apply(v, ex, [field]):
            raise vm.VariableError("That exact value is not in the plain text there. Links, code and other variables stay unchanged.")
        if body.get("everywhere"):
            ch.apply(v, ex, list(vm.paths(w)))
        v.setdefault("examples", []).append(ex)

    def _variable_create(self, w: dict, ch: vm.Change, body: dict) -> None:
        v = {"id": vm.new_id(), "kind": vm.clean_kind(body.get("kind")), "name": vm.clean_name(body.get("name")),
             "description": vm.clean_description(body.get("description")), "examples": [], "createdAt": iso(self.clock())}
        if v["name"].lower() in {str(x.get("name")).lower() for x in w.get("variables") or []}:
            raise vm.VariableError(f"There is already a variable named “{v['name']}”. Use a unique name.")
        if len(w.get("variables") or []) >= vm.MAX_VARIABLES:
            raise vm.VariableError(f"A workflow has at most {vm.MAX_VARIABLES} variables.")
        self._example(w, ch, v, body)
        ch.variables.append(v)

    def _variable_add_example(self, w: dict, ch: vm.Change, body: dict) -> None:
        self._example(w, ch, ch.find(body.get("variable_id")), body)

    def _variable_update(self, w: dict, ch: vm.Change, body: dict) -> None:
        v = ch.find(body.get("variable_id"))
        if "name" in body:
            name = vm.clean_name(body["name"])
            if name != v["name"]:
                if name.lower() != v["name"].lower() and name.lower() in {str(x.get("name")).lower() for x in w.get("variables") or []}:
                    raise vm.VariableError(f"There is already a variable named “{name}”. Use a unique name.")
                ch.rename(v["name"], name)
                v["name"] = name
        if "kind" in body:
            v["kind"] = vm.clean_kind(body["kind"])
        if "description" in body:
            v["description"] = vm.clean_description(body["description"])

    def _variable_remove_example(self, w: dict, ch: vm.Change, body: dict) -> None:
        v = ch.find(body.get("variable_id"))
        i = body.get("example")
        if not isinstance(i, int) or isinstance(i, bool) or not 0 <= i < len(v.get("examples") or []):
            raise vm.VariableError("That example is no longer there. Reload the workflow.")
        del v["examples"][i]  # the text keeps its references: the variable still stands for what changes

    def _variable_apply(self, w: dict, ch: vm.Change, body: dict) -> None:
        v = ch.find(body.get("variable_id"))
        if not ch.everywhere(v):
            raise vm.VariableError("No other place in this workflow's text holds these example values as plain text.")

    def _variable_delete(self, w: dict, ch: vm.Change, body: dict) -> None:
        v = ch.find(body.get("variable_id"))
        ch.restore(v)
        w["variables"] = [x for x in w["variables"] if x is not v]

    def _suggestion(self, w: dict, body: dict) -> dict:
        s = next((x for x in w.get("variableSuggestions") or [] if x.get("id") == body.get("suggestion_id")), None)
        if s is None:
            raise vm.VariableError("That suggestion is no longer offered. Reload the workflow.")
        w["variableSuggestions"] = [x for x in w["variableSuggestions"] if x is not s]
        return s

    def _variable_accept(self, w: dict, ch: vm.Change, body: dict) -> None:
        """The owner takes a suggestion, edited or not: it becomes their variable, with the examples whose moments memory
        still holds, and references wherever its values are in the text of the steps they came from (or, with
        `everywhere`, anywhere in the workflow)."""
        s = self._suggestion(w, body)
        examples = [{**e, "appliedIn": []} for e in s.get("examples") or []]
        if self.sources is not None:
            live = self.sources.moments(vm.refs({"variables": [{"examples": examples}]}))
            examples = [e for e in examples if all(x.get("ref") in live for x in e.get("sources") or [])]
        if not examples:
            raise vm.VariableError("The moments this suggestion came from are no longer in memory, so it cannot be used.")
        self._variable_create_from(w, ch, {**s, **{k: body[k] for k in ("name", "kind", "description") if k in body}}, examples,
                                   bool(body.get("everywhere")))

    def _variable_create_from(self, w: dict, ch: vm.Change, s: dict, examples: list[dict], everywhere: bool) -> None:
        v = {"id": vm.new_id(), "kind": vm.clean_kind(s.get("kind")), "name": vm.clean_name(s.get("name")),
             "description": vm.clean_description(s.get("description")), "examples": examples[:vm.MAX_EXAMPLES],
             "createdAt": iso(self.clock()), "suggested": True}
        if v["name"].lower() in {str(x.get("name")).lower() for x in w.get("variables") or []}:
            raise vm.VariableError(f"There is already a variable named “{v['name']}”. Rename the suggestion first.")
        for e in v["examples"]:
            step = vm.step_of(e.get("field"))
            if step is not None and step < len(w.get("stages") or []):
                ch.apply(v, e, [p for p in vm.paths(w) if vm.step_of(p) == step])
            if everywhere:
                ch.apply(v, e, list(vm.paths(w)))
        ch.variables.append(v)

    def _variable_dismiss(self, w: dict, ch: vm.Change, body: dict) -> None:
        s = self._suggestion(w, body)
        names = [x for x in w.get("dismissedVariables") or [] if x != str(s.get("name")).lower()]
        w["dismissedVariables"] = [*names, str(s.get("name")).lower()][-vm.MAX_DISMISSED:]

    def correct(self, wid: str, correction: str | None = None, answers: list | None = None) -> dict:
        """Free-text correction and answers to open questions. Maintain investigates them in the next cycle."""
        with self.lock:
            cat = self._mutable()
            w = next((w for w in cat["workflows"] if w["id"] == wid), None)
            if w is None:
                raise CatalogError("Workflow not found", 404)
            text = (correction if correction is not None else (w.get("userCorrection") or "").split(ANSWERS_HEADER)[0]) or ""
            if len(text) > 4000:
                raise CatalogError("Keep the correction within 4000 characters.")
            prior_answers = []
            if ANSWERS_HEADER in (w.get("userCorrection") or ""):
                try:
                    prior_answers = json.loads(w["userCorrection"].split(ANSWERS_HEADER, 1)[1])
                except ValueError:
                    prior_answers = []
            if answers is not None:
                clean = [{"question": str(a.get("question", ""))[:600], "answer": str(a.get("answer", ""))[:2000]}
                         for a in answers if isinstance(a, dict) and str(a.get("answer", "")).strip()]
                by_q = {a["question"]: a for a in prior_answers}
                by_q.update({a["question"]: a for a in clean})
                prior_answers = list(by_q.values())
            value = text.strip() + (ANSWERS_HEADER + json.dumps(prior_answers, ensure_ascii=False) if prior_answers else "")
            w["userCorrection"] = value.strip() or None
            w["needsWorkflowReview"] = bool(w["userCorrection"])
            w["correctedAt"] = iso(self.clock())
            ws = wsm.state(cat)
            if (ws.get("cycle") or {}).get("status") == "running":
                (ws["cycle"].setdefault("finished", {})).pop(wsm.MAINTAIN, None)  # re-open maintenance for this cycle
                ws["revision"] = wsm.revision(ws) + 1
                cat["agentWorkspace"] = ws
            cat["revision"] += 1
            self._write(cat)
        return w

    # ------------------------------------------------------------------ when evidence leaves the index
    def forget(self, start: datetime, end: datetime, expired_before: datetime | None = None) -> dict:
        """The owner's Forget of [start, end]: everything cited inside it is removed (and anything else that no longer
        resolves, classified by `expired_before`). Stars overlapping the range go too.

        Returns counts plus `ids`, the workflows that changed or were deleted, so the caller can drop skill drafts and
        guides built from them, and `owner_words`: the places the owner typed a detail that only the forgotten moments
        held (owner_words()). The owner's words are never changed; this only says where to look."""
        out = self._remove(Removal("forget", span=(start, end), expired_before=expired_before))
        with self.lock:
            stars = self.stars()
            keep = [x for x in stars if not _overlaps(x, start, end)]
            if len(keep) != len(stars):
                self._save_stars(keep)
                out["stars"] = len(stars) - len(keep)
        return out

    def reconcile_sources(self, reason: str, expired_before: datetime | None = None) -> dict:
        """The index lost moments for `reason` ("excluded" or "expired"): drop or flag whatever cites them."""
        if reason not in ("excluded", "expired"):
            raise ValueError("reason must be 'excluded' or 'expired'")
        return self._remove(Removal(reason, expired_before=expired_before))

    def _remove(self, rm: Removal) -> dict:
        """Scrub every record (current workflows and saved versions) in three passes: citations first, so every quote
        being removed is known; then the agents' text (_strip), against the tokens of all of them; then each record's
        status, deleting what has no evidence left. The workspace follows, then one write of main file and backup."""
        now = self.clock()
        # Forget only: other stores' owner text, read before the catalog's lock (their own locks may wait on this one).
        extra = list(self.owner_texts() or []) if rm.span and self.owner_texts is not None and self.sources is not None else []
        owner_tokens: set[str] = set()
        with self.lock:
            if not (self.path.exists() or self.backup.exists()):
                out = {"workflows": 0, "deleted": 0, "drafts": 0, "notes": 0, "ids": []}
                if rm.span:
                    out["owner_words"] = self._owner_words_without_catalog(rm, extra)
                return out
            cat = self._mutable()
            records = [*cat["workflows"], *(v["workflow"] for vs in cat["versions"].values() for v in vs)]
            moments: dict = {}
            if self.sources is not None:
                if rm.span:  # read before the index deletes them (the workflows store runs first)
                    drafts = ((cat.get("agentWorkspace") or {}).get("drafts") or {}).values()
                    wanted = identifiers(t for r in records for t in _agent_text(r) if isinstance(t, str))
                    wanted |= identifiers(t for r in records for t in vm.strings(r))
                    wanted |= identifiers(_prose([d.get("payload") for d in drafts]))
                    # The owner's words are only checked, never changed: their candidates are kept apart, so rm.tokens
                    # (what the agents' text loses) is exactly what it would be without them.
                    mine = identifiers(p["text"] for p in _owner_places(cat, self.profile(), self._kept_stars(rm.span), extra))
                    rm.doomed, tokens = self.sources.doomed(*rm.span, wanted | mine)
                    rm.tokens, owner_tokens = tokens & wanted, tokens & mine
                moments = self.sources.moments(set().union(*(cited_refs(r) | vm.refs(r) | frames.layout_refs(r) for r in records)))
                rm.live, rm.sources = set(moments) - rm.doomed, self.sources
            gone = {id(r): _scrub(r, rm) for r in records}
            for r in records:  # the owner's frame order keeps only frames memory still holds
                frames.prune(r, lambda ref: rm.status({"ref": ref}) is None)
            quoted_words = vocabulary(q for r in records for q in _quotes(r))  # every quote that stays
            held: dict[str, bool] = {}

            def standing(tokens: set[str]) -> set[str]:
                """The tokens memory still holds after this pass: in a quote that stays, or in a moment the index keeps
                (for Forget, outside the range). Each token is looked up once per pass."""
                ask = {t for t in tokens if t not in held and t not in quoted_words}
                if ask:
                    yes = self.sources.holds(ask, rm.span) if self.sources is not None else set()
                    held.update({t: t in yes for t in ask})
                return {t for t in tokens if t in quoted_words or held.get(t)}

            stripped = {id(r): _strip(r, rm, bool(gone[id(r)][REMOVED]), standing) for r in records}

            def settle(rec: dict) -> tuple[bool, bool]:
                """(changed, delete): settle one record and say whether it still stands. Losing only variable examples
                changes the record but not its standing: they are derived from the evidence, not part of it."""
                g, st = gone[id(rec)], stripped[id(rec)]
                if not (g[REMOVED] or g[EXPIRED] or st):
                    return bool(g[VARIABLES]), False
                _settle(rec, g, now, st)
                return True, bool(g[REMOVED]) and not cited_refs(rec)  # nothing left to stand on

            touched, deleted, kept_wfs = [], [], []
            for w in cat["workflows"]:
                changed, drop = settle(w)
                if changed:
                    touched.append(w["id"])
                if drop:
                    deleted.append(w["id"])
                else:
                    kept_wfs.append(w)
            versions_changed = 0
            for wid in list(cat["versions"]):
                keep = []
                for v in [] if wid in deleted else cat["versions"][wid]:
                    changed, drop = settle(v["workflow"])
                    versions_changed += changed
                    if not drop:
                        keep.append(v)
                if keep:
                    cat["versions"][wid] = keep
                else:
                    del cat["versions"][wid]
            for i, w in enumerate(kept_wfs):
                w["rank"] = i + 1
            cat["workflows"] = kept_wfs
            ws = wsm.state(cat)
            drafts, notes = _scrub_workspace(ws, rm, standing)
            changed = bool(touched or versions_changed or drafts or notes)
            if changed:
                c = ws.get("cycle") or {}
                if touched and c.get("status") in ("running", "paused"):
                    (c.setdefault("finished", {})).pop(wsm.MAINTAIN, None)  # Maintain rewrites what lost its evidence
                ws["revision"] = wsm.revision(ws) + 1
                cat["agentWorkspace"] = ws
                cat["revision"] += 1
            self._write(cat, scrub=True, notify=changed)  # also rewrites the backup, which may hold the removed copy
            out = {"workflows": len(touched), "deleted": len(deleted), "drafts": drafts, "notes": notes, "ids": touched}
            if rm.span:  # after the pass: a workflow deleted with its versions took the owner's text there with it
                gone_owner = owner_tokens - standing(owner_tokens) if owner_tokens else set()
                out["owner_words"] = owner_words(_owner_places(cat, self.profile(), self._kept_stars(rm.span), extra), gone_owner)
        return out

    def _kept_stars(self, span: tuple[datetime, datetime]) -> list[dict]:
        """The stars a Forget of `span` keeps (the rest go with it, notes and all)."""
        return [s for s in self.stars() if not _overlaps(s, *span)]

    def _owner_words_without_catalog(self, rm: Removal, extra: list[dict]) -> list[dict]:
        """owner_words when no catalog file exists yet: the profile, star notes and other stores' owner text."""
        if self.sources is None or not rm.span:
            return []
        places = _owner_places({}, self.profile(), self._kept_stars(rm.span), extra)
        mine = identifiers(p["text"] for p in places)
        if not mine:
            return []
        _, tokens = self.sources.doomed(*rm.span, mine)
        return owner_words(places, tokens - self.sources.holds(tokens, rm.span)) if tokens else []

    # ------------------------------------------------------------------ stars and profile (the owner's own words)
    def stars(self) -> list[dict]:
        return read_json(self.stars_path, [])

    def star(self, start: datetime, end: datetime, note: str | None = None) -> dict:
        now = self.clock()
        if end <= start:
            raise CatalogError("A starred session must end after it starts.")
        if end - start > timedelta(hours=24):
            raise CatalogError("A starred session is at most 24 hours.")
        if start > now:
            raise CatalogError("A starred session starts in the past.")
        s = {"id": str(uuid.uuid4()), "start": iso(start), "end": iso(end), "note": (note or "").strip()[:400] or None, "createdAt": iso(now)}
        with self.lock:
            self._save_stars(self.stars() + [s])
        return s

    def _save_stars(self, stars: list[dict]) -> None:
        write_json(self.stars_path, stars)

    def unstar(self, sid: str) -> bool:
        with self.lock:
            stars = self.stars()
            keep = [s for s in stars if s["id"] != sid]
            self._save_stars(keep)
        return len(keep) != len(stars)

    def profile(self) -> dict:
        return read_json(self.profile_path, {})

    def set_profile(self, about: str) -> dict:
        p = {"about": (about or "").strip()[:4000], "updatedAt": iso(self.clock())}
        write_json(self.profile_path, p)
        return p


def _mark_owner(w: dict, touched: set[str], edits: dict) -> None:
    """Fields whose references the owner changed are kept from the agents (reconcile); unless the owner also edited
    them, they stay agents' text for Forget (VARIABLES, not True)."""
    for path in touched:
        step = vm.step_of(path)
        if step is None:
            edits[path] = edits.get(path) or VARIABLES
            continue
        edits["stages"] = edits.get("stages") or VARIABLES
        s = w["stages"][step]
        target = s if not path.endswith("]") else s["procedure"][int(path.rsplit("[", 1)[1][:-1])]
        target["userEdited"] = target.get("userEdited") or VARIABLES


def _overlaps(star: dict, start: datetime, end: datetime) -> bool:
    a, b = parse_ts(star.get("start")), parse_ts(star.get("end"))
    return a is None or b is None or (a <= end and b >= start)


def _push_version(cat: dict, w: dict, by: str, now: datetime) -> None:
    snaps = cat["versions"].setdefault(w["id"], [])
    snaps.append({"revision": w.get("revision", 0), "savedAt": iso(now), "by": w.get("lastChangedBy") or by, "workflow": copy.deepcopy(w)})
    del snaps[:-MAX_VERSIONS]


def _content(w: dict) -> list:
    """What the owner reviews and an outside agent is given: the prose, the steps and their procedure. Not the
    evidence, timings or counts, which a new cycle refreshes without changing what the workflow says."""
    def stage(s: dict) -> list:
        return [s.get("name"), s.get("description"), s.get("openQuestions") or [],
                [[p.get("kind"), p.get("text"), p.get("quote")] for p in s.get("procedure") or []]]

    return [[w.get(f) for f in TEXT_FIELDS], [stage(s) for s in w.get("stages") or []],
            [w.get(k) or [] for k in ("variations", "handoffs", "openQuestions", "limitations")],
            [[b.get("label"), b.get("stage"), b.get("type"), b.get("detail")] for b in w.get("bottlenecks") or []],
            [r.get("summary") for r in ((w.get("timing") or {}).get("runs")) or []]]


def reconcile(previous: dict, updates: list[dict], through: str, *, by: str, now: datetime) -> dict:
    """Merge published workflows into the catalog. An id must name an existing workflow; no id means a new one.
    Absence from an update never removes a workflow. The owner's corrections and edited fields are kept.

    Review status belongs to the owner: an agent's update that changes what a reviewed workflow says (its prose, steps
    or procedure) takes "reviewed" away, with a note the console shows; an update that changes nothing keeps it.

    The owner's variables and dismissed suggestions are carried over untouched. Variables an update proposes become
    suggestions, re-checked with the earlier ones against the record as saved (variables.merge_suggestions)."""
    cat = copy.deepcopy(previous)
    current = cat["workflows"]
    seen, created, updated, ids, suggested = set(), 0, 0, [], []
    for w in updates:
        w = copy.deepcopy(w)
        offered, n_offered = w.pop("variableSuggestions", None) or [], w.pop("_variablesOffered", None)
        for k in ("variables", "dismissedVariables"):  # the owner's alone: never taken from an agent's update
            w.pop(k, None)
        prior_suggestions: list = []
        wid = w.get("id")
        if wid:
            if wid in seen:
                raise CatalogError("A workflow can only be updated once per commit.")
            seen.add(wid)
            prior = next((p for p in current if p["id"] == wid), None)
            if prior is None:
                raise CatalogError("Unknown workflow ID. Read the current catalog before updating, or use id null for a new job.")
            _push_version(cat, prior, "agent", now)
            edits = prior.get("userEdits") or {}
            for f in TEXT_FIELDS:
                if edits.get(f):
                    w[f] = prior.get(f)
            if edits.get("stages"):
                w["stages"] = prior.get("stages")
            for k in ("userCorrection", "userEdits", "userEditedAt", "reviewStatus", "reviewNote", "reviewReset", "archived",
                      "createdAt", "correctedAt", "variables", "dismissedVariables", frames.KEY):
                if k in prior:
                    w[k] = prior[k]
            prior_suggestions = prior.get("variableSuggestions") or []
            w["revision"] = int(prior.get("revision") or 0) + 1
            if prior.get("reviewStatus") in ("reviewed", "needs_edits") and _content(w) != _content(prior):
                if prior["reviewStatus"] == "reviewed":
                    w["reviewStatus"] = "unreviewed"
                w["reviewReset"] = {"reason": "changed", "note": REVIEW_RESET["changed"], "at": iso(now), "revision": w["revision"],
                                    "reviewedRevision": prior.get("revision")}
            w["needsWorkflowReview"] = False
            w["lastReviewedAt"] = through
            w["lastChangedBy"] = by
            w["catalogStatus"] = "current"
            current[current.index(prior)] = w
            updated += 1
        else:
            w["id"] = f"wf-{uuid.uuid4()}"
            w["revision"] = 1
            w["createdAt"] = through
            w["lastReviewedAt"] = through
            w["lastChangedBy"] = by
            w["catalogStatus"] = "current"
            w["reviewStatus"] = "unreviewed"
            current.append(w)
            created += 1
        # suggestions are checked against the record as saved (the owner's steps, when they were kept)
        merged, kept = vm.merge_suggestions(offered, prior_suggestions, w)
        w.pop("variableSuggestions", None)
        if merged:
            w["variableSuggestions"] = merged
        suggested.append(None if n_offered is None else {"offered": n_offered, "kept": kept})
        ids.append(w["id"])
    for i, w in enumerate(current):
        w["rank"] = i + 1
    cat["revision"] = int(cat.get("revision") or 0) + 1
    cat["checkedThrough"] = through
    cat["analyzedAt"] = iso(now)
    cat["changes"] = {"created": created, "updated": updated}
    cat["_ids"] = ids
    cat["_suggested"] = suggested  # per update: {offered, kept} when it proposed variables (for the publish receipt)
    return cat


def all_refs(cat: dict) -> set[str]:
    return set().union(*(cited_refs(w) for w in cat["workflows"])) if cat["workflows"] else set()
