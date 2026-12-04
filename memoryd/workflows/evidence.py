"""Verify and normalise a workflow an agent wants to publish. The model plans; this boundary checks.

Every citation is {timestamp, app} (plus a quote for procedure items and timing boundaries). It is resolved against
memory.sqlite exactly: a moment captured in that second, in that app, inside the publishing agent's own scope. A quote
must appear word for word in that moment's text as the gate released it (masked per the grant), ignoring only line
wrapping and spacing. A literal match proves the quote exists, not that it supports the claim: judging that is the
review agent's job. Nothing generated is ever trusted as an excerpt.

normalize_workflow() turns one proposed workflow (the output contract below) into a catalog record: verified stages,
procedure, timing runs, bottlenecks, limitations and a quality grade. Incomplete or unverifiable payloads raise
EvidenceError with a message the agent can act on; nothing is saved.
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

    def ref(self) -> dict:
        m = self.moment
        out = {"timestamp": iso(m.ts), "app": cited_app(m), "source": m.source, "ref": m.ref}
        if m.speaker:
            out["speaker"] = m.speaker
        return out

    def evidence(self) -> dict:
        out = self.ref()
        out["detail"] = self.detail[:2000]
        if self.moment.window:
            out["window"] = self.moment.window
        return out


def cited_app(m: Moment) -> str:
    return m.app or ("Audio" if m.source == "audio" else "?")


class Resolver:
    """Resolves citations against the index, inside one grant's scope and look-back. The recorder of record."""

    def __init__(self, index: MemoryIndex, grant: Grant, start: datetime, end: datetime, exclusions: Exclusions | None = None):
        self.index, self.grant, self.start, self.end, self.exclusions = index, grant, start, end, exclusions
        self._cache: dict[tuple[str, str], list[Point]] = {}
        self.reads = 0

    def points(self, timestamp, app) -> list[Point]:
        t = parse_ts(timestamp)
        a = _s(app)
        if t is None or a is None:
            return []
        second = t.replace(microsecond=0)
        key = (iso(second), a.lower())
        if key in self._cache:
            return self._cache[key]
        self.reads += 1
        if self.reads > MAX_SOURCE_READS:
            raise EvidenceError("The workflow cites too many sources to validate in one save. Keep evidence compact and retry.")
        found = []
        for m in self.index.moments_in(None, second, second + timedelta(microseconds=999_999)):
            if m.source == "audio":
                ok = a.lower() in AUDIO_APPS or a.lower() == (m.speaker or "").lower()
            else:
                ok = (m.app or "").lower() == a.lower()
            if ok and in_scope(m, self.grant, self.start, self.end, self.exclusions)[0]:
                found.append(Point(m, redact(m.text, self.grant.redact).text))
        self._cache[key] = found
        return found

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


def _days(evidence: list[dict], audio: bool = True) -> int:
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
            questions.append("This proposed step has no verified procedural detail. Confirm what actually happened.")
        apps = _strings(st.get("apps"), 8, 80)
        for e in evidence:
            if e["app"] not in apps and e.get("source") != "audio":
                apps.append(e["app"])
        stages.append({
            "name": _s(st["name"], 200), "description": _s(st["description"], 2000),
            "timing": normalize_timing(st, resolver), "procedure": procedure, "openQuestions": questions, "apps": apps,
            "confidence": _bounded(st.get("confidence")), "observedOccurrences": len(evidence), "observedDays": _days(evidence),
            "evidence": evidence,
        })

    sequence = ordered_capture_sequence(stages, item.get("captureSequence"))
    limitations = _strings(item.get("limitations"), 8)
    if not sequence:
        limitations.append("No ordered capture example covers every step. These references do not establish one end-to-end occurrence.")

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
    if _days(procedural) < 2:
        limitations.append("Only one captured day supports this candidate; repetition is not established.")

    supported = sum(1 for s in stages if s["procedure"])
    stage_coverage = supported * 100 // len(stages)
    repeated = sum(1 for s in stages if s["observedDays"] >= 2)
    repeated_coverage = repeated * 100 // len(stages)
    confidence = _bounded(item.get("confidence"))
    distinct, direct = _days(evidence), _days(evidence, audio=False)
    count = len(evidence)
    if confidence >= 75 and direct >= 2 and stage_coverage == 100 and repeated_coverage >= 75:
        grade = "strong"
    elif confidence >= 55 and count >= 2 and stage_coverage >= 50 and repeated_coverage >= 50:
        grade = "good"
    else:
        grade = "limited"
    plural = lambda n, w: f"{n} {w}{'' if n == 1 else 's'}"  # noqa: E731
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
        "repetitions": distinct, "frequency": f"Observed on {plural(distinct, 'captured day')}",
        "timing": normalize_timing(item, resolver), "confidence": confidence, "apps": apps,
        "people": _strings(item.get("people"), 12, 120), "teams": _strings(item.get("teams"), 8, 120),
        "handoffs": _strings(item.get("handoffs"), 10), "variations": _strings(item.get("variations"), 10),
        "stages": stages, "bottlenecks": bottlenecks, "evidence": evidence,
        "quality": {"grade": grade, "evidenceCount": count, "distinctDays": distinct, "stageEvidenceCoverage": stage_coverage,
                    "repeatedStageCoverage": repeated_coverage,
                    "reasons": [f"{plural(count, 'captured reference')} matched this map",
                                f"Evidence spans {plural(distinct, 'separate day')}",
                                f"Non-audio evidence spans {plural(direct, 'separate day')}",
                                f"{supported} of {len(stages)} stages have supporting procedural details",
                                f"{repeated} of {len(stages)} stages were observed on more than one day"]},
    }


def cited_refs(w: dict) -> set[str]:
    """Every moment a catalog record cites: evidence, procedure, timing boundaries, bottlenecks, the capture sequence."""
    refs: set[str] = set()

    def timing(t):
        for r in (t or {}).get("runs") or []:
            for b in (r.get("start"), r.get("end")):
                if b and b.get("ref"):
                    refs.add(b["ref"])

    for e in w.get("evidence") or []:
        refs.add(e.get("ref"))
    for e in w.get("captureSequence") or []:
        refs.add(e.get("ref"))
    timing(w.get("timing"))
    for s in w.get("stages") or []:
        for e in s.get("evidence") or []:
            refs.add(e.get("ref"))
        for p in s.get("procedure") or []:
            refs.add(p.get("ref"))
        timing(s.get("timing"))
    for b in w.get("bottlenecks") or []:
        refs.add((b.get("evidence") or {}).get("ref"))
    refs.discard(None)
    return refs
