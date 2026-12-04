"""Projections: the only thing that ever leaves the machine when the owner shares.

A share is a new text artifact built from a workflow, a skill draft or a hand-written note, never the object itself.
It is assembled from an allow-list of prose fields, block by block, so memory itself cannot reach it: a projection
never reads a workflow's evidence, moment text, excerpts, window titles, URLs, speakers, screenshot or frame
references, timestamps, people, teams, bottlenecks, limitations or the owner's private corrections, under any
combination of options. Verified quotes are the one piece of captured text that can leave, and only when the sharer
turns that block on, and only while the moment they came from still exists (the service projects the catalog's owner
record, which drops a quote whose moment is gone). Every string, including the sharer's own edits, is masked with every
kind `memoryd/redact.py` knows, and every URL in it loses its credentials, query values and fragment through the same
function ingest stores URLs with (`ingest.clean_url`). The counts are shown in the preview.

From the workflow record this reads only: title, description, trigger, outcome, apps, variations, handoffs,
openQuestions, variables (the owner's: names, and one example's value and source moment), stages (name, description, apps, openQuestions, timing runs'
boundary timestamps, procedure kind/text/quote/ref/timestamp), reviewStatus, and the `timestamp`/`ref` of every
citation (kept on the owner's machine for Forget, never put in the projection).
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime

from ..ingest import clean_url
from ..redact import ALL_TYPES, redact

VERIFIED_NOTE = "Verified against the author's memory by text match, not execution-tested."
SKILL_NOTE = "A skill draft, not execution-tested. It arrives as a draft and is never installed automatically."
PROC_KINDS = ("action", "input", "output", "decision", "check")
NOTE_TYPES = ("decision", "status", "handoff")
STATUS_STATES = ("done", "in_progress", "next", "blocked")
MAX_TEXT, MAX_TITLE, MAX_ITEMS = 8000, 200, 100
SKILL_SOURCE_MARK = "\n\n## Memory Layer source"


class ProjectionError(ValueError):
    pass


@dataclass(frozen=True)
class Block:
    id: str
    label: str
    default: bool
    editable: bool = True


# The design's table: overview, steps with their procedure text, variable names, variations and handoffs are on by
# default; verified quotes (masked), timing, variable example values and open questions are off until ticked.
WORKFLOW_BLOCKS = (
    Block("overview", "Overview: title, what it does, what starts and ends it, apps", True),
    Block("steps", "Steps and their procedure", True),
    Block("variables", "Variable names", True),
    Block("variations", "Variations", True),
    Block("handoffs", "Handoffs", True),
    Block("quotes", "Verified quotes from your memory (masked)", False, editable=False),
    Block("timing", "Timing (minutes per run)", False, editable=False),
    Block("variable_examples", "Variable example values", False),
    Block("open_questions", "Open questions", False),
)
SKILL_BLOCKS = (Block("skill", "Skill name, description and instructions", True),)
NOTE_BLOCKS = (Block("note", "The note", True, editable=False),)


@dataclass
class Projection:
    kind: str
    content: dict  # the sealed body without format, id, author, version and kind (added when it is sealed)
    blocks: list[dict]
    mask_counts: dict
    quotes: list[dict] = field(default_factory=list)  # [{ref, ts, chars}] of the quotes included: the receipt's `released`
    timestamps: list[str] = field(default_factory=list)  # every citation of the source, for Forget (never shared)
    refs: list[str] = field(default_factory=list)  # every moment the source cites, for exclusions (never shared)
    source: dict = field(default_factory=dict)  # {kind, id, revision}; ids only
    source_key: str | None = None  # the same source shared again to the same space updates the same item


# A URL inside free text: with a scheme, starting with www., or a bare host followed by a path, query or fragment.
_URL = re.compile(r"(?i)(?:\b[a-z][a-z0-9+.\-]*://|\bwww\.)[^\s<>\"'`]+"
                  r"|(?<![\w@.\-])(?:[a-z0-9\-]+\.)+[a-z]{2,}(?::\d{1,5})?[/?#][^\s<>\"'`]*")
_URL_TAIL = ".,;:!?)]}"


def strip_urls(text: str, counts: Counter | None = None) -> str:
    """Every URL in `text` as ingest stores URLs (`ingest.clean_url`): no user:password@, query values or fragment.
    Counted as URL when something was dropped. Masking the rest of the string is the caller's job."""
    def repl(m: re.Match) -> str:
        url, tail = m.group(0), ""
        while url and url[-1] in _URL_TAIL:  # sentence punctuation after a URL is not part of it
            url, tail = url[:-1], url[-1] + tail
        if not any(c in url for c in "?#@"):
            return m.group(0)
        clean = clean_url(url, ())
        if clean != url and counts is not None:
            counts["URL"] += 1
        return clean + tail

    return _URL.sub(repl, text)


class Masker:
    """Masks every string with every kind redact.py knows, strips URL query values and fragments, and keeps count."""

    def __init__(self):
        self.counts: Counter = Counter()

    def text(self, v, limit: int = MAX_TEXT) -> str | None:
        if not isinstance(v, str):
            return None
        out = redact(strip_urls(v.strip()[:limit], self.counts), ALL_TYPES)
        self.counts.update(out.counts)
        return out.text.strip() or None

    def texts(self, v, limit: int = MAX_TEXT, top: int = MAX_ITEMS) -> list[str]:
        if isinstance(v, str):
            v = v.splitlines()
        if not isinstance(v, list):
            return []
        return [t for t in (self.text(x, limit) for x in v[:top]) if t]


# ---------------------------------------------------------------------------------------------- what the source cites
def _walk(v, key: str, out: set) -> None:
    if isinstance(v, dict):
        for k, x in v.items():
            if k == key and isinstance(x, str) and x:
                out.add(x)
            else:
                _walk(x, key, out)
    elif isinstance(v, list):
        for x in v:
            _walk(x, key, out)


def cited(w: dict) -> tuple[list[str], list[str]]:
    """(timestamps, refs) of every citation in a workflow record, however the catalog nests them."""
    ts, refs = set(), set()
    _walk(w, "timestamp", ts)
    _walk(w, "ref", refs)
    return sorted(ts), sorted(refs)


def _ts(s) -> datetime | None:
    if not isinstance(s, str):
        return None
    try:
        t = datetime.fromisoformat(s.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return t if t.tzinfo else None


def _timing(t) -> dict | None:
    """Minutes per run from the cited boundaries (never the boundaries themselves, nor the run summaries)."""
    if not isinstance(t, dict):
        return None
    mins = []
    for r in t.get("runs") or []:
        a, b = _ts(((r or {}).get("start") or {}).get("timestamp")), _ts(((r or {}).get("end") or {}).get("timestamp"))
        if a and b and b > a:
            mins.append((b - a).total_seconds() / 60)
    if mins:
        return {"runs": len(mins), "average_minutes": round(sum(mins) / len(mins), 1), "min_minutes": round(min(mins), 1),
                "max_minutes": round(max(mins), 1)}
    avg = t.get("averageMinutes")
    if isinstance(avg, (int, float)) and not isinstance(avg, bool) and avg > 0:
        n = t.get("sampleCount")
        return {"runs": n if isinstance(n, int) else None, "average_minutes": round(float(avg), 1)}
    return None


# ---------------------------------------------------------------------------------------------- a workflow
def _variables(w: dict) -> list[tuple[str, str | None, dict | None]]:
    """(name, one example value, the moment that value came from) for each of the owner's variables. The catalog
    stores {name, examples: [{value, sources: [{ref, timestamp}]}]} (workflows/variables.py); an example whose moment
    is gone has no value in the owner's record and is skipped. Never the agents' unaccepted suggestions."""
    out = []
    for v in w.get("variables") or [] if isinstance(w.get("variables"), list) else []:
        if isinstance(v, str):
            out.append((v, None, None))
        elif isinstance(v, dict) and isinstance(v.get("name"), str):
            ex, src = v.get("example"), None
            if ex is None and isinstance(v.get("examples"), list):
                first = next((e for e in v["examples"] if isinstance(e, str) or (isinstance(e, dict) and isinstance(e.get("value"), str))), None)
                if isinstance(first, dict):
                    ex, src = first["value"], next(iter(first.get("sources") or []), None)
                else:
                    ex = first
            out.append((v["name"], ex if isinstance(ex, str) else None, src if isinstance(src, dict) else None))
    return out[:MAX_ITEMS]


def workflow_values(w: dict) -> tuple[dict, dict[str, Masker], list[dict]]:
    """Each block's masked value as the preview shows it, one masker per block (so the preview counts only what is
    included), and the quotes' references (kept local, for the receipt). Quotes stay unmasked here and are masked
    when they are attached, only if their block is on."""
    ms = {b.id: Masker() for b in WORKFLOW_BLOCKS}
    stages = w.get("stages") if isinstance(w.get("stages"), list) else []
    steps, quotes, refs, step_timing = [], [], [], []
    questions = [{"step": None, "text": q} for q in ms["open_questions"].texts(w.get("openQuestions"), 1000)]
    for i, s in enumerate(stages[:MAX_ITEMS], start=1):
        s = s if isinstance(s, dict) else {}
        proc = []
        for p in (s.get("procedure") or [])[:MAX_ITEMS] if isinstance(s.get("procedure"), list) else []:
            if not isinstance(p, dict) or p.get("kind") not in PROC_KINDS:
                continue
            text = ms["steps"].text(p.get("text"))
            if not text:
                continue
            proc.append({"kind": p["kind"], "text": text})
            if isinstance(p.get("quote"), str) and p["quote"].strip():
                quotes.append({"step": i, "item": len(proc), "quote": p["quote"]})
                refs.append({"ref": p.get("ref"), "ts": p.get("timestamp")})
        steps.append({"name": ms["steps"].text(s.get("name"), MAX_TITLE) or f"Step {i}",
                      "description": ms["steps"].text(s.get("description")) or "",
                      "apps": ms["steps"].texts(s.get("apps"), 80, 20), "procedure": proc})
        t = _timing(s.get("timing"))
        if t:
            step_timing.append({"step": i, **t})
        questions += [{"step": i, "text": q} for q in ms["open_questions"].texts(s.get("openQuestions"), 1000)]
    variables = _variables(w)
    o = ms["overview"]
    values = {
        "overview": {"title": o.text(w.get("title"), MAX_TITLE) or "Untitled workflow", "description": o.text(w.get("description")) or "",
                     "trigger": o.text(w.get("trigger"), 1000) or "", "outcome": o.text(w.get("outcome"), 1000) or "",
                     "apps": o.texts(w.get("apps"), 80, 20)},
        "steps": steps,
        "variables": [n for n in (ms["variables"].text(name, 120) for name, *_ in variables) if n],
        "variations": ms["variations"].texts(w.get("variations"), 1000),
        "handoffs": ms["handoffs"].texts(w.get("handoffs"), 1000),
        "quotes": quotes,
        "timing": {"workflow": _timing(w.get("timing")), "steps": step_timing},
        "variable_examples": [{"name": n, "example": e} for n, e in
                              ((ms["variable_examples"].text(n, 120), ms["variable_examples"].text(e, 400)) for n, e, _ in variables if e) if n and e],
        "open_questions": questions,
    }
    return values, ms, refs


def _available(values: dict) -> dict[str, bool]:
    t = values["timing"]
    return {"overview": True, "steps": bool(values["steps"]), "variables": bool(values["variables"]),
            "variations": bool(values["variations"]), "handoffs": bool(values["handoffs"]), "quotes": bool(values["quotes"]),
            "timing": bool(t["workflow"] or t["steps"]), "variable_examples": bool(values["variable_examples"]),
            "open_questions": bool(values["open_questions"])}


def _clean_edit(block: str, value, m: Masker):
    """An edit in the same shape as the block's value, validated and masked like everything else."""
    if block == "overview":
        if not isinstance(value, dict) or set(value) - {"title", "description", "trigger", "outcome", "apps"}:
            raise ProjectionError("Edit the overview as {title, description, trigger, outcome, apps}.")
        out = {k: m.text(value[k], MAX_TITLE if k == "title" else MAX_TEXT) or "" for k in ("title", "description", "trigger", "outcome") if k in value}
        if "apps" in value:
            out["apps"] = m.texts(value["apps"], 80, 20)
        return out
    if block == "steps":
        if not isinstance(value, list) or not value or len(value) > MAX_ITEMS:
            raise ProjectionError(f"Edit the steps as a list of 1 to {MAX_ITEMS} steps.")
        steps = []
        for i, s in enumerate(value, start=1):
            if not isinstance(s, dict) or set(s) - {"name", "description", "apps", "procedure"} or not m.text(s.get("name")):
                raise ProjectionError(f"Step {i} needs a name (and only name, description, apps and procedure).")
            proc = []
            for p in s.get("procedure") or []:
                if not isinstance(p, dict) or set(p) - {"kind", "text"} or p.get("kind") not in PROC_KINDS:
                    raise ProjectionError(f"Each detail of step {i} needs a kind ({', '.join(PROC_KINDS)}) and a text, nothing else.")
                text = m.text(p.get("text"))
                if text:
                    proc.append({"kind": p["kind"], "text": text})
            steps.append({"name": m.text(s["name"], MAX_TITLE), "description": m.text(s.get("description")) or "",
                          "apps": m.texts(s.get("apps"), 80, 20), "procedure": proc[:MAX_ITEMS]})
        return steps
    if block in ("variables", "variations", "handoffs"):
        if not isinstance(value, (list, str)) or (isinstance(value, list) and not all(isinstance(x, str) for x in value)):
            raise ProjectionError(f"Edit {block} as a list of lines.")
        return m.texts(value, 120 if block == "variables" else 1000)
    if block == "variable_examples":
        pairs = value.items() if isinstance(value, dict) else [((x or {}).get("name"), (x or {}).get("example")) for x in value] \
            if isinstance(value, list) and all(isinstance(x, dict) for x in value) else None
        if pairs is None:
            raise ProjectionError("Edit the example values as {name: example} or a list of {name, example}.")
        return [{"name": n, "example": e} for n, e in ((m.text(n, 120), m.text(e, 400)) for n, e in pairs) if n and e]
    if block == "open_questions":
        if isinstance(value, (str, list)) and all(isinstance(x, str) for x in (value if isinstance(value, list) else [value])):
            return [{"step": None, "text": q} for q in m.texts(value, 1000)]
        if isinstance(value, list) and all(isinstance(x, dict) for x in value):
            out = []
            for x in value:
                step = x.get("step")
                if step is not None and (not isinstance(step, int) or isinstance(step, bool) or step < 1):
                    raise ProjectionError("An open question's step is a step number or null.")
                t = m.text(x.get("text"), 1000)
                if t:
                    out.append({"step": step, "text": t})
            return out
        raise ProjectionError("Edit the open questions as a list of lines or of {step, text}.")
    raise ProjectionError(f"The {block} block cannot be edited.")


def _choices(blocks_spec: tuple[Block, ...], options: dict) -> tuple[dict[str, bool], dict]:
    if not isinstance(options, dict) or set(options) - {"blocks", "edits", "project"}:
        raise ProjectionError("Options are {blocks: {id: on}, edits: {id: value}, project: name}.")
    ids = {b.id: b for b in blocks_spec}
    chosen = options.get("blocks") or {}
    edits = options.get("edits") or {}
    if not isinstance(chosen, dict) or not isinstance(edits, dict):
        raise ProjectionError("blocks and edits are objects keyed by block id.")
    for k in [*chosen, *edits]:
        if k not in ids:
            raise ProjectionError(f"Unknown block {k!r}; blocks are {', '.join(ids)}.")
    for k in edits:
        if not ids[k].editable:
            raise ProjectionError(f"The {k} block cannot be edited: turn it off instead.")
    return {b.id: bool(chosen.get(b.id, b.default)) for b in blocks_spec}, edits


def _project(options: dict, m: Masker) -> str | None:
    p = options.get("project")
    if p is None:
        return None
    if not isinstance(p, str) or not p.strip():
        raise ProjectionError("A project is a name.")
    return m.text(p, 120)


def project_workflow(w: dict, options: dict | None = None) -> Projection:
    """The shareable projection of one reviewed workflow."""
    if not isinstance(w, dict) or not w.get("id"):
        raise ProjectionError("Workflow not found.")
    if w.get("reviewStatus") != "reviewed":
        raise ProjectionError("Only a workflow you marked as reviewed can be shared. Review it first.")
    options = options or {}
    on, edits = _choices(WORKFLOW_BLOCKS, options)
    values, maskers, quote_refs = workflow_values(w)
    original_steps = values["steps"]
    edited_blocks = []
    for k, v in edits.items():
        em = Masker()
        new = _clean_edit(k, v, em)
        if k == "overview":
            new = {**values["overview"], **new}
        if new != values[k]:
            values[k], maskers[k] = new, em
            edited_blocks.append(k)
    avail = _available(values)
    included = [b.id for b in WORKFLOW_BLOCKS if on[b.id] and avail[b.id]]
    if "steps" not in included:  # quotes sit next to the steps they support; examples next to their variable names
        included = [b for b in included if b != "quotes"]
    if "variables" not in included:
        included = [b for b in included if b != "variable_examples"]
    if "overview" not in included and "steps" not in included:
        raise ProjectionError("Turn on at least the overview or the steps.")
    counts: Counter = Counter()
    for b in included:
        counts.update(maskers[b].counts)

    wf: dict = {}
    if "overview" in included:
        wf.update(values["overview"])
    released: list[dict] = []
    steps: list[dict] = []
    if "steps" in included:
        steps = [{"n": i, **s, "procedure": [dict(p) for p in s["procedure"]]} for i, s in enumerate(values["steps"], start=1)]
        if "quotes" in included:
            qm = Masker()
            for q, ref in zip(values["quotes"], quote_refs):
                si, ii = q["step"] - 1, q["item"] - 1
                # a verified quote stays only next to the unedited detail it was verified for
                if si < min(len(steps), len(original_steps)) and ii < min(len(steps[si]["procedure"]), len(original_steps[si]["procedure"])) \
                        and steps[si]["procedure"][ii]["text"] == original_steps[si]["procedure"][ii]["text"]:
                    text = qm.text(q["quote"], 1200)
                    if text:
                        steps[si]["procedure"][ii]["quote"] = text
                        released.append({"ref": ref["ref"], "ts": ref["ts"], "chars": len(text)})
            counts.update(qm.counts)
        if "timing" in included:
            for t in values["timing"]["steps"]:
                si = t["step"] - 1
                if si < min(len(steps), len(original_steps)) and steps[si]["name"] == original_steps[si]["name"]:
                    steps[si]["timing"] = {k: v for k, v in t.items() if k != "step"}
        for s in steps:
            if not s["apps"]:
                del s["apps"]
        wf["steps"] = steps
    if "variables" in included:
        ex = {v["name"]: v["example"] for v in values["variable_examples"]} if "variable_examples" in included else {}
        wf["variables"] = [{"name": n, **({"example": ex[n]} if n in ex else {})} for n in values["variables"]]
        if ex and "variable_examples" not in edited_blocks:  # captured text leaving the machine: on the receipt, like quotes
            for name, _e, src in _variables(w):
                shown = Masker().text(name, 120)
                if src and src.get("ref") and shown in ex:
                    released.append({"ref": src["ref"], "ts": src.get("timestamp"), "chars": len(ex[shown])})
    for k in ("variations", "handoffs"):
        if k in included:
            wf[k] = values[k]
    if "open_questions" in included:
        top = []
        for q in values["open_questions"]:
            if q["step"] is None:
                top.append(q["text"])
            elif q["step"] <= len(steps):
                steps[q["step"] - 1].setdefault("open_questions", []).append(q["text"])
            else:
                top.append(f"Step {q['step']}: {q['text']}")
        if top:
            wf["open_questions"] = top
    if "timing" in included and values["timing"]["workflow"]:
        wf["timing"] = {"basis": "elapsed minutes between two verified moments, including pauses", **values["timing"]["workflow"]}

    content = {"workflow": wf, "blocks": included, "edited": bool(edited_blocks), "edited_blocks": sorted(edited_blocks),
               "verification": VERIFIED_NOTE}
    pm = Masker()
    project = _project(options, pm)
    if project:
        content["project"] = project
        counts.update(pm.counts)
    ts, refs = cited(w)
    blocks = [{"id": b.id, "label": b.label, "default": b.default, "on": on[b.id], "available": avail[b.id], "editable": b.editable,
               "included": b.id in included, "edited": b.id in edited_blocks,
               "value": values[b.id] if b.id != "quotes" else  # the owner's own preview: masked, as it would leave
               [{"step": q["step"], "item": q["item"], "quote": Masker().text(q["quote"], 1200)} for q in values["quotes"]]}
              for b in WORKFLOW_BLOCKS]
    return Projection("workflow", content, blocks, dict(counts), released, ts, refs,
                      {"kind": "workflow", "id": w["id"], "revision": w.get("revision")}, f"workflow:{w['id']}")


# ---------------------------------------------------------------------------------------------- a skill draft
def project_skill(draft: dict, workflow: dict | None, options: dict | None = None) -> Projection:
    """A skill draft's text. Its source workflow must be reviewed too: the draft was written from it."""
    if not isinstance(draft, dict) or not draft.get("instructions"):
        raise ProjectionError("No skill draft for this workflow. Draft one first.")
    if not isinstance(workflow, dict) or workflow.get("reviewStatus") != "reviewed":
        raise ProjectionError("Only a skill drafted from a workflow you marked as reviewed can be shared. Review the workflow first.")
    options = options or {}
    on, edits = _choices(SKILL_BLOCKS, options)
    if not on["skill"]:
        raise ProjectionError("A skill item needs the skill block.")
    m = Masker()
    value = {"name": m.text(draft.get("name"), 80) or "skill", "description": m.text(draft.get("description"), 1000) or "",
             "instructions": m.text(str(draft.get("instructions")).split(SKILL_SOURCE_MARK)[0], 60000) or ""}
    edited = []
    if "skill" in edits:
        e = edits["skill"]
        if not isinstance(e, dict) or set(e) - {"name", "description", "instructions"}:
            raise ProjectionError("Edit the skill as {name, description, instructions}.")
        em = Masker()
        new = {**value, **{k: em.text(e[k], {"name": 80, "description": 1000}.get(k, 60000)) or "" for k in e}}
        if new != value:
            value, m, edited = new, em, ["skill"]
    content = {"skill": value, "blocks": ["skill"], "edited": bool(edited), "edited_blocks": edited, "verification": SKILL_NOTE}
    counts = Counter(m.counts)
    pm = Masker()
    project = _project(options, pm)
    if project:
        content["project"] = project
        counts.update(pm.counts)
    ts, refs = cited(workflow)
    blocks = [{"id": "skill", "label": SKILL_BLOCKS[0].label, "default": True, "on": True, "available": True, "editable": True,
               "included": True, "edited": bool(edited), "value": value}]
    return Projection("skill", content, blocks, dict(counts), [], ts, refs,
                      {"kind": "skill", "id": workflow["id"], "revision": workflow.get("revision")}, f"skill:{workflow['id']}")


# ---------------------------------------------------------------------------------------------- a hand-written note
def project_note(note: dict, options: dict | None = None) -> Projection:
    """A short project note written by the owner: a decision, a status (done, in progress, next, blocked) or a handoff.
    A status replaces the author's previous status for the same project."""
    if not isinstance(note, dict):
        raise ProjectionError("A note is {type, project, text}.")
    _choices(NOTE_BLOCKS, options or {})
    typ = note.get("type")
    if typ not in NOTE_TYPES:
        raise ProjectionError(f"A note is a {', a '.join(NOTE_TYPES)}.")
    m = Masker()
    project = m.text(note.get("project"), 120)
    text = m.text(note.get("text"), 4000)
    if not project:
        raise ProjectionError("A note belongs to a project: give its name.")
    if not text:
        raise ProjectionError("Write the note.")
    if isinstance(note.get("text"), str) and len(note["text"].strip()) > 4000:
        raise ProjectionError("Keep a note within 4000 characters.")
    body = {"type": typ, "project": project, "text": text}
    if typ == "status":
        if note.get("state") not in STATUS_STATES:
            raise ProjectionError(f"A status is one of {', '.join(STATUS_STATES)}.")
        body["state"] = note["state"]
    if typ == "handoff":
        to = m.text(note.get("to"), 120)
        if not to:
            raise ProjectionError("A handoff names the teammate it is for.")
        body["to"] = to
    content = {"note": body, "blocks": ["note"], "edited": False, "edited_blocks": []}
    blocks = [{"id": "note", "label": NOTE_BLOCKS[0].label, "default": True, "on": True, "available": True, "editable": False,
               "included": True, "edited": False, "value": body}]
    key = f"status:{project.lower()}" if typ == "status" else None
    return Projection("note", content, blocks, dict(m.counts), [], [], [], {"kind": "note", "type": typ}, key)


# ---------------------------------------------------------------------------------------------- reading it back
def _texts_ok(v, top: int = MAX_ITEMS * 2) -> bool:
    return isinstance(v, list) and len(v) <= top and all(isinstance(x, str) and len(x) <= 60000 for x in v)


def content_problem(c: dict) -> str | None:
    """Why an opened teammate's item is not in a shape this version can show, or None. Teammates' content is data from
    another machine: only these shapes reach the library, whatever the item says about itself."""
    if type(c.get("format")) is not int or c.get("format") != 1:
        return "the item's format is not supported"
    if not isinstance(c.get("blocks", []), list) or not isinstance(c.get("edited", False), bool):
        return "the item's blocks are malformed"
    for k in ("verification", "project"):
        if k in c and (not isinstance(c[k], str) or len(c[k]) > 1000):
            return f"the item's {k} is malformed"
    kind = c.get("kind")
    if kind == "workflow":
        w = c.get("workflow")
        if not isinstance(w, dict):
            return "a workflow item without a workflow"
        for k in ("title", "description", "trigger", "outcome"):
            if k in w and (not isinstance(w[k], str) or len(w[k]) > MAX_TEXT):
                return f"the workflow's {k} is malformed"
        for k in ("apps", "variations", "handoffs", "open_questions"):
            if k in w and not _texts_ok(w[k]):
                return f"the workflow's {k} are malformed"
        steps = w.get("steps", [])
        if not isinstance(steps, list) or len(steps) > MAX_ITEMS:
            return "the workflow's steps are malformed"
        for s in steps:
            if not (isinstance(s, dict) and isinstance(s.get("name"), str) and isinstance(s.get("description", ""), str)
                    and isinstance(s.get("n", 1), int) and _texts_ok(s.get("apps", [])) and _texts_ok(s.get("open_questions", []))
                    and isinstance(s.get("procedure", []), list) and len(s.get("procedure", [])) <= MAX_ITEMS
                    and all(isinstance(p, dict) and p.get("kind") in PROC_KINDS and isinstance(p.get("text"), str)
                            and isinstance(p.get("quote", ""), str) for p in s.get("procedure", []))
                    and isinstance(s.get("timing", {}), dict)):
                return "a step of the workflow is malformed"
        if "variables" in w and not (isinstance(w["variables"], list) and all(
                isinstance(v, dict) and isinstance(v.get("name"), str) and isinstance(v.get("example", ""), str) for v in w["variables"])):
            return "the workflow's variables are malformed"
        if "timing" in w and not isinstance(w["timing"], dict):
            return "the workflow's timing is malformed"
        return None
    if kind == "skill":
        s = c.get("skill")
        if not (isinstance(s, dict) and all(isinstance(s.get(k), str) for k in ("name", "description", "instructions"))):
            return "a skill item without a skill"
        return None
    if kind == "note":
        n = c.get("note")
        if not (isinstance(n, dict) and n.get("type") in NOTE_TYPES and isinstance(n.get("project"), str) and n["project"]
                and isinstance(n.get("text"), str) and len(n["text"]) <= 4000 and isinstance(n.get("state", ""), str)
                and isinstance(n.get("to", ""), str)):
            return "a note item without a valid note"
        return None
    return "the item's kind is not supported"


def render(content: dict, author: str | None = None) -> str:
    """A readable rendering of a projection (Markdown), for the preview and the library."""
    kind = content.get("kind")
    by = f" — shared by {author}" if author else ""
    out: list[str] = []
    if kind == "workflow":
        w = content.get("workflow") or {}
        out += [f"# {w.get('title') or 'Untitled workflow'}{by}", ""]
        if w.get("description"):
            out += [w["description"], ""]
        for label, k in (("Starts when", "trigger"), ("Ends with", "outcome")):
            if w.get(k):
                out.append(f"**{label}:** {w[k]}  ")
        if w.get("apps"):
            out.append(f"**Apps:** {', '.join(w['apps'])}  ")
        if (w.get("timing") or {}).get("average_minutes"):
            t = w["timing"]
            out.append(f"**Time per run:** about {t['average_minutes']} min" + (f" across {t['runs']} timed runs" if t.get("runs") else "") + "  ")
        for s in w.get("steps") or []:
            out += ["", f"## {s['n']}. {s['name']}"]
            if s.get("description"):
                out += ["", s["description"]]
            if (s.get("timing") or {}).get("average_minutes"):
                out.append(f"_About {s['timing']['average_minutes']} min._")
            for p in s.get("procedure") or []:
                out.append(f"- **{p['kind'].capitalize()}:** {p['text']}")
                if p.get("quote"):
                    out.append(f"  > {p['quote']}")
            for q in s.get("open_questions") or []:
                out.append(f"- _Open question:_ {q}")
        if w.get("variables"):
            out += ["", "## Variables", ""] + [f"- {v['name']}" + (f" (e.g. {v['example']})" if v.get("example") else "") for v in w["variables"]]
        for title, k in (("Variations", "variations"), ("Handoffs", "handoffs"), ("Open questions", "open_questions")):
            if w.get(k):
                out += ["", f"## {title}", ""] + [f"- {x}" for x in w[k]]
        out += ["", f"_{content.get('verification') or VERIFIED_NOTE}_"]
    elif kind == "skill":
        s = content.get("skill") or {}
        out += [f"# Skill: {s.get('name')}{by}", "", s.get("description") or "", "", s.get("instructions") or "", "",
                f"_{content.get('verification') or SKILL_NOTE}_"]
    elif kind == "note":
        n = content.get("note") or {}
        head = {"decision": "Decision", "status": "Status", "handoff": "Handoff"}.get(n.get("type"), "Note")
        extra = f" ({str(n.get('state')).replace('_', ' ')})" if n.get("state") else f" for {n['to']}" if n.get("to") else ""
        out += [f"# {head}{extra} · {n.get('project')}{by}", "", n.get("text") or ""]
    if content.get("project") and kind != "note":
        out.insert(1, f"_Project: {content['project']}_")
    if content.get("edited"):
        out += ["", f"_Edited by the author before sharing ({', '.join(content.get('edited_blocks') or [])})._"]
    return "\n".join(out).strip() + "\n"
