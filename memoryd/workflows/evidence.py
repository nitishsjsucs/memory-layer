"""Verify and normalise a workflow an agent wants to publish. The model plans; this boundary checks.

Every citation is {timestamp, app} (plus a quote for procedure items and timing boundaries). It is resolved against
memory.sqlite exactly: a moment captured in that second, in that app, inside the publishing agent's own scope. A quote
must appear word for word in that moment's text as the gate released it (masked per the grant), ignoring only line
wrapping and spacing. A literal match proves the quote exists, not that it supports the claim: judging that is the
review agent's job. Nothing generated is ever trusted as an excerpt.

normalize_workflow() turns one proposed workflow (the output contract below) into a catalog record: verified stages,
procedure, timing runs, bottlenecks, limitations and a quality grade. Incomplete or unverifiable payloads raise
EvidenceError with a message the agent can act on; nothing is saved.

A record holds references, not memory: each evidence point is {timestamp, app, source, ref}. The moment's text, window
title and speaker stay in the index, where Forget, retention and exclusions reach them, and are rendered at read time
under the reader's own access. Only the short quotes that were verified (procedure items, timing boundaries) are kept.

Proposed variables (`variables`, optional) are suggestions for the owner, never part of the verified record: one is
kept only if every example value is found in a verified quote of the stage it names (variables.py), and a payload with
none, or with only unsupported ones, is verified and saved exactly as without them.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timedelta

from ..capture import Moment
from ..db import iso
from ..index import MemoryIndex
from ..policy import Exclusions, Grant
from ..redact import redact
from ..scope import in_scope
from .variables import suggestions_from

KINDS = ("action", "input", "output", "decision", "check")
BOTTLENECK_TYPES = ("waiting", "switching", "rework", "handoff", "unclear")
CONTROLS = ("direct", "influence", "external", "required")
MAX_STAGES, MAX_PROCEDURE, MAX_EVIDENCE, MAX_TIMING_RUNS, MAX_SOURCE_READS = 20, 12, 20, 30, 240
AUDIO_APPS = {"audio", "conversation", "meeting", "microphone"}

# One workflow object, as the agents publish it. Mirrors what the review agent hands to publish.
OUTPUT_CONTRACT = {
    "id": "string|null (an existing catalog id only for the same job: same trigger and outcome; null for a new job)",
    "title": "string (the job, in the user's terms: a verb and an object, e.g. 'Handle a refund request')",
    "description": "string",
    "trigger": "string (what starts it)",
    "outcome": "string (what observably ends it)",
    "confidence": "integer 0-100",
    "apps": ["string"], "people": ["string"], "teams": ["string"], "handoffs": ["string"], "variations": ["string"],
    "openQuestions": ["string"], "limitations": ["string"],
    "timingRuns": [{"start": {"timestamp": "string", "app": "string", "quote": "string"},
                    "end": {"timestamp": "string", "app": "string", "quote": "string"}, "summary": "string"}],
    "captureSequence": [{"timestamp": "string", "app": "string"}],
    "stages": [{"name": "string", "description": "string", "confidence": "integer", "apps": ["string"],
                "procedure": [{"kind": "action|input|output|decision|check", "text": "string", "timestamp": "string",
                               "app": "string", "quote": "string"}],
                "timingRuns": ["same shape as above"], "openQuestions": ["string"],
                "evidence": [{"timestamp": "string", "app": "string"}]}],
    "bottlenecks": [{"label": "string", "stage": "string (a stage name)", "type": "waiting|switching|rework|handoff|unclear",
                     "control": "direct|influence|external|required", "controlReason": "string", "detail": "string",
                     "confidence": "integer"}],
    "evidence": [{"timestamp": "string", "app": "string"}],
    "variables": [{"kind": "input|output", "name": "string (what changes between runs, in the user's terms)", "description": "string",
                   "examples": [{"stage": "string (a stage name)", "value": "string (copied exactly from a quote in that stage's procedure)"}]}],
}
OUTPUT_CONTRACT_TEXT = json.dumps(OUTPUT_CONTRACT, separators=(",", ":"))


class EvidenceError(ValueError):
    pass


def parse_ts(s) -> datetime | None:
    if not isinstance(s, str) or not s.strip():
        return None
    try:
        t = datetime.fromisoformat(s.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return t if t.tzinfo else None


def contains_quote(text: str, quote: str) -> bool:
    """Exact words in order; line wrapping and runs of spaces do not matter. A traceability gate, not semantic proof."""
    q = " ".join((quote or "").split())
    return bool(q) and q in " ".join((text or "").split())


def _s(v, limit: int | None = None) -> str | None:
    if not isinstance(v, str) or not v.strip():
        return None
    v = v.strip()
    return v[:limit] if limit else v


def _strings(v, limit: int, chars: int = 600) -> list[str]:
    out: list[str] = []
    for x in v if isinstance(v, list) else []:
        s = _s(x, chars)
        if s and s not in out:
            out.append(s)
        if len(out) >= limit:
            break
    return out


def _bounded(v, top: int = 100) -> int:
    try:
        return max(0, min(top, int(v)))
    except (TypeError, ValueError):
        return 0


@dataclass(frozen=True)
class Point:
    moment: Moment
    detail: str  # the moment's text as the grant releases it (masked)

    @property
    def source(self) -> str:
        return self.moment.source

    def evidence(self) -> dict:
        """The stored evidence point: where the moment is, never what it says (see the module docstring)."""
        m = self.moment
        return {"timestamp": iso(m.ts), "app": cited_app(m), "source": m.source, "ref": m.ref}


EVIDENCE_KEYS = ("timestamp", "app", "source", "ref")


def cited_app(m: Moment) -> str:
    return m.app or ("Audio" if m.source == "audio" else "?")


def cites(m: Moment, app: str) -> bool:
    """Whether a citation's app names this moment: its app, or for audio a microphone label or the speaker."""
    a = app.lower()
    if m.source == "audio":
        return a in AUDIO_APPS or a == (m.speaker or "").lower()
    return (m.app or "").lower() == a


def at_second(index: MemoryIndex, timestamp, app) -> list[Moment]:
    """Every stored moment a {timestamp, app} citation names: captured in that second, in that app. No scope."""
    t = parse_ts(timestamp)
    a = _s(app)
    if t is None or a is None:
        return []
    second = t.replace(microsecond=0)
    return [m for m in index.moments_in(None, second, second + timedelta(microseconds=999_999)) if cites(m, a)]


class Sources:
    """The index as the catalog's own housekeeping sees it (no agent scope): which cited moments still exist."""

    def __init__(self, index: MemoryIndex):
        self.index = index

    def moments(self, refs) -> dict[str, Moment]:
        return self.index.moments_by_refs(refs)

    def exists(self, timestamp, app) -> bool:
        return bool(at_second(self.index, timestamp, app))

    def doomed(self, start: datetime, end: datetime, wanted: set[str]) -> tuple[set[str], set[str]]:
        """What Forget of [start, end] is about to delete, read before the index deletes it: the refs (merged aliases
        included) and those of `wanted` (tokens the agents' text holds) that the moments' text, window titles and URLs
        contain, so a long range costs no more memory than the catalog's own text. The workflows store runs before the
        index for this. Same selection as MemoryIndex.delete_range: any moment whose span overlaps."""
        from ..db import to_us
        from .distinctive import identifiers

        conn = self.index.db.conn()
        span = (to_us(end), to_us(start))
        refs: set[str] = set()
        tokens: set[str] = set()
        for ref, text, window, url in conn.execute(
                "SELECT ref, text, window, url FROM moments WHERE ts <= ? AND coalesce(last_ts, ts) >= ?", span):
            refs.add(ref)
            tokens |= identifiers((text, window, url)) & wanted
        refs |= {r[0] for r in conn.execute("SELECT mr.ref FROM merged_refs mr JOIN moments m ON m.id = mr.moment_id "
                                            "WHERE m.ts <= ? AND coalesce(m.last_ts, m.ts) >= ?", span)}
        return refs, tokens

    HOLDS_SCAN = 2000  # full-text matches confirmed per token before it counts as not held (removing is the safe side)

    def holds(self, tokens: set[str], span: tuple[datetime, datetime] | None = None) -> set[str]:
        """Which of `tokens` (pieces, as distinctive.py makes them) some moment the index still holds contains, leaving
        out the moments Forget of `span` is about to delete (delete_range's overlap rule). One full-text phrase lookup
        per token, each match confirmed on the moment's own text, window title and URL; nothing else is loaded. A
        token held only in a URL path (the full-text index has the site, not the path) counts as not held."""
        import re

        from ..db import to_us
        from .distinctive import vocabulary

        conn = self.index.db.conn()
        sql = ("SELECT m.text, m.window, m.url FROM chunks_fts JOIN chunks c ON c.id = chunks_fts.rowid "
               "JOIN moments m ON m.id = c.moment_id WHERE chunks_fts MATCH ?")
        tail: list = []
        if span:
            sql += " AND NOT (m.ts <= ? AND coalesce(m.last_ts, m.ts) >= ?)"
            tail = [to_us(span[1]), to_us(span[0])]
        out: set[str] = set()
        for t in tokens:
            terms = re.findall(r"[0-9a-z]+", t)  # how the full-text index splits it: "v1.4.7" -> v1 4 7, "#4801" -> 4801
            if not terms:
                continue
            for text, window, url in conn.execute(sql + " LIMIT ?", ['"' + " ".join(terms) + '"', *tail, self.HOLDS_SCAN]):
                if t in vocabulary((text, window, url)):
                    out.add(t)
                    break
        return out


class Resolver:
    """Resolves citations against the index, inside one grant's scope and look-back. The recorder of record."""

    def __init__(self, index: MemoryIndex, grant: Grant, start: datetime, end: datetime, exclusions: Exclusions | None = None):
        self.index, self.grant, self.start, self.end, self.exclusions = index, grant, start, end, exclusions
        self._cache: dict[tuple[str, str], list[Point]] = {}
        self.reads = 0

    def points(self, timestamp, app, *, counted: bool = True) -> list[Point]:
        t = parse_ts(timestamp)
        a = _s(app)
        if t is None or a is None:
            return []
        key = (iso(t.replace(microsecond=0)), a.lower())
        if key in self._cache:
            return self._cache[key]
        if counted:  # a publish is bounded; re-checking what an agent reads back is not
            self.reads += 1
            if self.reads > MAX_SOURCE_READS:
                raise EvidenceError("The workflow cites too many sources to validate in one save. Keep evidence compact and retry.")
        found = [Point(m, redact(m.text, self.grant.redact).text) for m in at_second(self.index, timestamp, a) if self.sees(m)]
        self._cache[key] = found
        return found

    def sees(self, m: Moment) -> bool:
        return in_scope(m, self.grant, self.start, self.end, self.exclusions)[0]

    def visible(self, refs) -> dict[str, Moment]:
        """The cited moments that still exist and are inside this grant: what a stored reference may be shown through."""
        return {r: m for r, m in self.index.moments_by_refs(refs).items() if self.sees(m)}

    def has(self, timestamp, app) -> bool:
        """A {timestamp, app} citation names a moment this grant can read (not counted against the publish budget)."""
        return bool(self.points(timestamp, app, counted=False))

    def point(self, timestamp, app) -> Point | None:
        ps = self.points(timestamp, app)
        return ps[0] if ps else None

    def quoted(self, timestamp, app, quote: str, sources=("screen", "input")) -> Point | None:
        for p in self.points(timestamp, app):
            if p.source in sources and contains_quote(p.detail, quote):
                return p
        return None


def _key(e: dict) -> str:
    return f"{e['timestamp']}|{e['app'].lower()}"


def clean_evidence(raw, resolver: Resolver, limit: int = MAX_EVIDENCE) -> list[dict]:
    seen, out = set(), []
    for item in raw if isinstance(raw, list) else []:
        if not isinstance(item, dict):
            continue
        p = resolver.point(item.get("timestamp"), item.get("app"))
        if p is None:
            continue
        e = p.evidence()
        if _key(e) in seen:
            continue
        seen.add(_key(e))
        out.append(e)
        if len(out) >= limit:
            break
    return out


def normalize_procedure(stage: dict, resolver: Resolver) -> tuple[list[dict], list[dict]]:
    """Procedure items whose quote is found in a screen or input moment at exactly that time and app. Returns the items
    and the evidence points they cite (added to the stage's evidence, so every procedure claim stays traceable)."""
    items, cited = [], []
    for d in stage.get("procedure") if isinstance(stage.get("procedure"), list) else []:
        if not isinstance(d, dict) or d.get("kind") not in KINDS:
            continue
        text, quote = _s(d.get("text")), _s(d.get("quote"))
        if not text or not quote or len(quote) > 1200:
            continue
        p = resolver.quoted(d.get("timestamp"), d.get("app"), quote)
        if p is None:
            continue
        e = p.evidence()
        items.append({"kind": d["kind"], "text": text[:800], "quote": quote, "timestamp": e["timestamp"], "app": e["app"], "ref": e["ref"]})
        cited.append(e)
        if len(items) >= MAX_PROCEDURE:
            break
    return items, cited


def normalize_timing(value: dict, resolver: Resolver) -> dict | None:
    """Agent-identified complete occurrences, each bounded by two verified quotes. Elapsed time, never active time."""
    proposed = value.get("timingRuns")
    if proposed is None or proposed == []:
        return None
    if not isinstance(proposed, list):
        raise EvidenceError("timingRuns must be an array")
    if len(proposed) > MAX_TIMING_RUNS:
        raise EvidenceError("Keep at most 30 representative timing runs per workflow or step")

    def boundary(b) -> tuple[datetime, dict]:
        b = b if isinstance(b, dict) else {}
        t = parse_ts(b.get("timestamp"))
        if t is None:
            raise EvidenceError("Timing needs an exact source timestamp")
        app = _s(b.get("app"))
        if app is None:
            raise EvidenceError("Timing needs a source app")
        quote = _s(b.get("quote"))
        if quote is None or not (12 <= len(quote) <= 1200):
            raise EvidenceError("Cite the source text supporting each timing boundary (12 to 1200 characters)")
        p = resolver.quoted(b.get("timestamp"), app, quote)
        if p is None:
            raise EvidenceError("Timing boundary does not match captured source text")
        return p.moment.ts, {"timestamp": iso(p.moment.ts), "app": cited_app(p.moment), "quote": quote, "ref": p.moment.ref}

    runs = []
    for run in proposed:
        run = run if isinstance(run, dict) else {}
        start, s = boundary(run.get("start"))
        end, e = boundary(run.get("end"))
        if end <= start:
            raise EvidenceError("A timing run must finish after it starts")
        summary = _s(run.get("summary"))
        if not summary:
            raise EvidenceError("Explain why the timing boundaries belong to one complete occurrence")
        runs.append((start, end, {"start": s, "end": e, "summary": summary[:400]}))
    runs.sort(key=lambda r: r[0])
    if any(b[0] < a[1] for a, b in zip(runs, runs[1:])):
        raise EvidenceError("Timing runs overlap or repeat. Keep each occurrence once")
    minutes = [(e - s).total_seconds() / 60 for s, e, _ in runs]
    return {"basis": "estimated-elapsed", "sampleCount": len(runs), "averageMinutes": round(sum(minutes) / len(minutes), 1),
            "minMinutes": round(min(minutes), 1), "maxMinutes": round(max(minutes), 1), "runs": [r for _, _, r in runs]}


def distinct_days(evidence: list[dict], audio: bool = True) -> int:
    out = set()
    for e in evidence:
        if not audio and e.get("source") == "audio":
            continue
        t = parse_ts(e.get("timestamp"))
        if t:
            out.add(t.astimezone().date())
    return len(out)


def ordered_capture_sequence(stages: list[dict], proposed) -> list[dict]:
    """An agent-selected end-to-end example: one screen moment per stage, strictly in time order. Never manufactured."""
    if not isinstance(proposed, list) or len(proposed) != len(stages):
        return []
    previous, seq = None, []
    for stage, ref in zip(stages, proposed):
        ref = ref if isinstance(ref, dict) else {}
        t = parse_ts(ref.get("timestamp"))
        app = (_s(ref.get("app")) or "").lower()
        point = next((e for e in stage["evidence"] if parse_ts(e["timestamp"]) == t and e["app"].lower() == app
                      and e.get("source") != "audio"), None)
        if point is None or t is None or (previous is not None and t <= previous):
            return []
        previous = t
        seq.append({k: point[k] for k in ("timestamp", "app", "ref")})
    return seq


# Notes memoryd itself adds to a record (as opposed to what the agents wrote): catalog.py keeps these when it removes
# the agents' uncited observations after a deletion.
NOTE_NO_PROCEDURE = "This proposed step has no verified procedural detail. Confirm what actually happened."
NOTE_NO_SEQUENCE = "No ordered capture example covers every step. These references do not establish one end-to-end occurrence."
NOTE_ONE_DAY = "Only one captured day supports this candidate; repetition is not established."


def normalize_workflow(item: dict, resolver: Resolver) -> dict:
    """One proposed workflow -> a verified catalog record (no id, revision or owner fields yet)."""
    if not isinstance(item, dict):
        raise EvidenceError("Publication payload must be a workflow object matching outputContract.")
    for f in ("title", "description"):
        if not _s(item.get(f)):
            raise EvidenceError(f"Incomplete workflow: {f} must be a non-empty string. Update the draft payload to match outputContract and "
                                "retry; this is not an evidence or recurrence judgment. No workflow was saved.")
    raw_stages = item.get("stages")
    if not isinstance(raw_stages, list) or len(raw_stages) < 2:
        raise EvidenceError("Incomplete workflow: stages must contain at least two described stages. Research notes alone cannot be published. "
                            "Update the draft payload to match outputContract and retry. No workflow was saved.")
    for i, st in enumerate(raw_stages):
        for f in ("name", "description"):
            if not isinstance(st, dict) or not _s(st.get(f)):
                raise EvidenceError(f"Incomplete workflow: stages[{i}].{f} must be a non-empty string. Update the draft payload and retry. "
                                    "No workflow was saved.")

    stages = []
    for st in raw_stages[:MAX_STAGES]:
        evidence = clean_evidence(st.get("evidence"), resolver, limit=40)
        procedure, cited = normalize_procedure(st, resolver)
        keys = {_key(e) for e in evidence}
        for e in cited:
            if _key(e) not in keys:
                keys.add(_key(e))
                evidence.append(e)
        cited_keys = {_key(e) for e in cited}
        evidence = [e for i, e in enumerate(evidence) if i < 4 or _key(e) in cited_keys]
        questions = _strings(st.get("openQuestions"), 6)
        if not procedure:
            questions.append(NOTE_NO_PROCEDURE)
        apps = _strings(st.get("apps"), 8, 80)
        for e in evidence:
            if e["app"] not in apps and e.get("source") != "audio":
                apps.append(e["app"])
        stages.append({
            "name": _s(st["name"], 200), "description": _s(st["description"], 2000),
            "timing": normalize_timing(st, resolver), "procedure": procedure, "openQuestions": questions, "apps": apps,
            "confidence": _bounded(st.get("confidence")), "observedOccurrences": len(evidence), "observedDays": distinct_days(evidence),
            "evidence": evidence,
        })

    sequence = ordered_capture_sequence(stages, item.get("captureSequence"))
    limitations = _strings(item.get("limitations"), 8)
    if not sequence:
        limitations.append(NOTE_NO_SEQUENCE)

    names = {s["name"].lower(): s for s in stages}
    bottlenecks = []
    for b in (item.get("bottlenecks") if isinstance(item.get("bottlenecks"), list) else [])[:12]:
        if not isinstance(b, dict):
            continue
        label, stage, detail = _s(b.get("label"), 200), _s(b.get("stage"), 200), _s(b.get("detail"), 1000)
        kind = b.get("type") if b.get("type") in BOTTLENECK_TYPES else "unclear"
        control, reason = b.get("control"), _s(b.get("controlReason"), 600)
        conf = _bounded(b.get("confidence"))
        if not (label and stage and detail) or stage.lower() not in names or conf < 50 or control not in CONTROLS or not reason:
            continue
        ev = names[stage.lower()]["evidence"]
        if not ev:
            continue
        bottlenecks.append({"label": label, "stage": names[stage.lower()]["name"], "type": kind, "control": control, "controlReason": reason,
                            "detail": detail, "estimatedMinutesPerRun": 0, "confidence": conf,
                            "evidence": {k: ev[0][k] for k in ("timestamp", "app", "ref")}})

    evidence = clean_evidence(item.get("evidence"), resolver)
    seen = {_key(e) for e in evidence}
    for e in (e for s in stages for e in s["evidence"]):
        if _key(e) not in seen and len(evidence) < MAX_EVIDENCE:
            seen.add(_key(e))
            evidence.append(e)
    procedural = [e for e in evidence if e.get("source") != "audio"]
    if not procedural:
        raise EvidenceError("This workflow has no stage evidence matching captured screen or input records. Check stages[].evidence "
                            "timestamp/app references against what the memory tools returned and retry. Recurrence is not required. "
                            "No workflow was saved.")
    if distinct_days(procedural) < 2:
        limitations.append(NOTE_ONE_DAY)

    supported = sum(1 for s in stages if s["procedure"])
    confidence = _bounded(item.get("confidence"))
    proposed = {}
    if "variables" in item:  # suggestions travel apart from the record; catalog.reconcile files them (see variables.py)
        kept, _ = suggestions_from(item.get("variables"), stages)
        offered = item["variables"] if isinstance(item["variables"], list) else []
        proposed = {"variableSuggestions": kept, "_variablesOffered": len(offered)}
    distinct = distinct_days(evidence)
    apps = _strings(item.get("apps"), 12, 80)
    for e in procedural:
        if e["app"] not in apps:
            apps.append(e["app"])
    return {
        "id": _s(item.get("id")),
        "title": _s(item["title"], 200), "description": _s(item["description"], 4000),
        "trigger": _s(item.get("trigger"), 600) or "Not clear from the captured period",
        "outcome": _s(item.get("outcome"), 600) or "Not clear from the captured period",
        "evidenceVersion": 3,
        "evidenceStatus": "supported-steps" if supported == len(stages) else "candidate",
        "captureSequence": sequence, "openQuestions": _strings(item.get("openQuestions"), 8), "limitations": limitations,
        "repetitions": distinct, "frequency": frequency(distinct),
        "timing": normalize_timing(item, resolver), "confidence": confidence, "apps": apps,
        "people": _strings(item.get("people"), 12, 120), "teams": _strings(item.get("teams"), 8, 120),
        "handoffs": _strings(item.get("handoffs"), 10), "variations": _strings(item.get("variations"), 10),
        "stages": stages, "bottlenecks": bottlenecks, "evidence": evidence,
        "quality": quality(stages, evidence, confidence), **proposed,
    }


def _plural(n: int, w: str) -> str:
    return f"{n} {w}{'' if n == 1 else 's'}"


def frequency(days: int) -> str:
    return f"Observed on {_plural(days, 'captured day')}"


def quoted(s: dict) -> bool:
    """A stage has verified procedure: at least one item still carries its quote (an expired item keeps only its claim)."""
    return any(p.get("quote") for p in s.get("procedure") or [])


def quality(stages: list[dict], evidence: list[dict], confidence: int, notes: tuple[str, ...] = ()) -> dict:
    """The grade, from what the record can still show: its evidence points and its quoted procedure. Used when a
    workflow is published and again whenever evidence is deleted or expires, so the grade never outlives its sources."""
    n = max(1, len(stages))
    supported = sum(1 for s in stages if quoted(s))
    repeated = sum(1 for s in stages if distinct_days(s.get("evidence") or []) >= 2)
    stage_coverage, repeated_coverage = supported * 100 // n, repeated * 100 // n
    distinct, direct, count = distinct_days(evidence), distinct_days(evidence, audio=False), len(evidence)
    if confidence >= 75 and direct >= 2 and stage_coverage == 100 and repeated_coverage >= 75:
        grade = "strong"
    elif confidence >= 55 and count >= 2 and stage_coverage >= 50 and repeated_coverage >= 50:
        grade = "good"
    else:
        grade = "limited"
    return {"grade": grade, "evidenceCount": count, "distinctDays": distinct, "stageEvidenceCoverage": stage_coverage,
            "repeatedStageCoverage": repeated_coverage,
            "reasons": [f"{_plural(count, 'captured reference')} matched this map",
                        f"Evidence spans {_plural(distinct, 'separate day')}",
                        f"Non-audio evidence spans {_plural(direct, 'separate day')}",
                        f"{supported} of {len(stages)} stages have supporting procedural details",
                        f"{repeated} of {len(stages)} stages were observed on more than one day", *notes]}


def live_ref(item: dict | None) -> str | None:
    """The moment an item cites, unless it has expired (an expired item keeps its address but stands on nothing)."""
    return None if not item or item.get("expired") else item.get("ref")


def stage_refs(s: dict) -> set[str]:
    refs = {live_ref(e) for e in s.get("evidence") or []} | {live_ref(p) for p in s.get("procedure") or []}
    for r in ((s.get("timing") or {}).get("runs")) or []:
        refs |= {live_ref(r.get("start")), live_ref(r.get("end"))}
    refs.discard(None)
    return refs


def cited_refs(w: dict) -> set[str]:
    """Every moment a catalog record still cites: evidence, procedure, timing boundaries, bottlenecks, the capture sequence."""
    refs: set[str] = {live_ref(e) for e in [*(w.get("evidence") or []), *(w.get("captureSequence") or [])]}
    for r in ((w.get("timing") or {}).get("runs")) or []:
        refs |= {live_ref(r.get("start")), live_ref(r.get("end"))}
    for s in w.get("stages") or []:
        refs |= stage_refs(s)
    refs |= {live_ref(b.get("evidence")) for b in w.get("bottlenecks") or []}
    refs.discard(None)
    return refs
