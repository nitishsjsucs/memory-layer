"""What an outside agent may see of the workflow catalog: shaped by its own scope, minimised, masked and budgeted.

The catalog was written by Memory Layer's workflow agents under their own grant. Another agent sees a workflow only
when the owner has marked it reviewed (the owner decides what is shared wider), and then only through the moments it
could have read itself:
- every moment the workflow still cites is inside its scope: the whole workflow (title, trigger, outcome, steps, quotes);
- only some are: the steps whose evidence is all inside its scope, and no title or summary, because those were
  written from moments it may not see ("part of this workflow is outside your access");
- none are: nothing, counted as withheld.
A step whose evidence was deleted or has expired cites nothing that can be checked against a scope, so it is withheld.
A fully visible workflow comes with the owner's variables (name, kind, description, where used; its text already
writes them as "{name}"). Their example values are captured text, released only as quotes are: with the `text` field,
when every moment the value came from is inside the scope, masked, charged to the budget and listed on the receipt. A
partial workflow gets no variables, and an agent's unaccepted suggestions are never released.
Archived and unreviewed workflows are never released; an unreviewed one is counted as `not_reviewed`, never named.
Memory Layer's own workflow agents read the catalog through the workspace instead, unaffected by review.
The owner's own assistant (SEES_UNREVIEWED) is shown unreviewed workflows too, each marked as not reviewed: it helps
the owner review them, and only answers the owner. Its scope still shapes every one exactly as above.
"""

from __future__ import annotations

from datetime import datetime

from ..db import iso
from ..index import MemoryIndex
from ..policy import Exclusions, Grant
from ..scope import in_scope
from . import variables as vm
from .evidence import cited_refs, stage_refs

PARTIAL_NOTE = "Part of this workflow is outside your access, so its name and summary are withheld."
NOT_REVIEWED_NOTE = "Some workflows are shared only after the user reviews them in Memory Layer."
SEES_UNREVIEWED = frozenset({"ml_assistant"})  # the owner's assistant (memoryd/assistant/): it helps review them
NOT_REVIEWED_MARK = "not reviewed by the owner yet"


def releasable(workflows: list[dict], client_id: str | None = None) -> tuple[list[dict], dict[str, str]]:
    """The workflows an outside agent may be shown at all, and the ids held back with their reason (for the receipt's
    counts only: a held-back workflow is never named to the agent)."""
    out, held = [], {}
    for w in workflows:
        if w.get("archived"):
            continue
        if w.get("reviewStatus") != "reviewed" and client_id not in SEES_UNREVIEWED:
            held[w["id"]] = "not_reviewed"
            continue
        out.append(w)
    return out, held


def visible_refs(index: MemoryIndex, workflows: list[dict], g: Grant, start: datetime, end: datetime, ex: Exclusions | None) -> dict:
    """The cited moments (and the moments the owner's variable examples came from) inside the agent's scope."""
    refs = set().union(*(cited_refs(w) | _example_refs(w) for w in workflows)) if workflows else set()
    return {ref: m for ref, m in index.moments_by_refs(refs).items() if in_scope(m, g, start, end, ex)[0]}


def _example_refs(w: dict) -> set[str]:
    return vm.refs({"variables": w.get("variables") or []})  # the owner's variables only, never suggestions


def release_variables(w: dict, visible: dict, rel) -> list[dict]:
    """The owner's variables for an agent that sees the whole workflow (see the module docstring). Each variable is one
    entry, whole or left out (the release is then truncated): its name, kind, description and where it is used, and,
    when the grant releases `text`, its examples (possibly none). An example value is captured text, so only one whose
    moments are all inside the agent's scope is in the entry, and each released value is cited to them."""
    out = []
    for v in w.get("variables") or []:
        if not v.get("name") or v.get("kind") not in vm.KINDS:
            continue
        values, sources = [], []
        for e in v.get("examples") or []:
            src = [x.get("ref") for x in e.get("sources") or []]
            if e.get("value") and src and all(r in visible for r in src):
                values.append(e["value"])
                sources.append(src)
        e = rel.entry({"name": (v["name"], 100, None), "description": (v.get("description"), 300, None),
                       "used_in": ([vm.label(p) for p in vm.uses(w, v["name"])], 60, None), "examples": (values, 200, "text")})
        if e is None or not e.get("name"):
            continue
        for value, src in zip(e.get("examples") or [], sources):  # the masked value as released, to its first moment
            rel.cite(visible[src[0]], value)
            for r in src[1:]:
                rel.cite(visible[r])
        out.append({"name": e["name"], "kind": v["kind"], **{k: e[k] for k in ("description", "used_in", "examples") if k in e}})
    return out


def matches(w: dict, q: str | None) -> bool:
    if not q:
        return True
    hay = " ".join(str(w.get(k) or "") for k in ("title", "description", "trigger", "outcome")).lower()
    return all(t in hay for t in q.lower().split())


def shown(w: dict, visible: dict) -> bool:
    """Whether any of the workflow is inside the agent's scope: release_workflow releases it, budget allowing."""
    refs = cited_refs(w)
    vis = refs & visible.keys()
    if not vis:
        return False
    return vis == refs or any((sr := stage_refs(s)) and sr <= visible.keys() for s in w.get("stages") or [])


def release_workflow(w: dict, g: Grant, visible: dict, rel, *, detail: bool) -> dict | None:
    """One workflow for one agent, or None when none of it is inside the agent's scope (see `shown`) or the budget
    has no room for it. Everything goes out through `rel` (gate.Release): each entry (the summary, a step, a procedure
    item, a bottleneck, a timed run) whole, with only the fields the grant releases, or not at all."""
    refs = cited_refs(w)
    vis = refs & visible.keys()
    if not vis:
        return None
    full = vis == refs
    f = set(g.fields)
    timing = w.get("timing") or {}
    item: dict = {"id": w["id"]}
    if full:  # the summary first: a workflow is never released without its title
        head = rel.entry({"workflow": (w.get("title"), 160, None), "trigger": (w.get("trigger"), 300, None),
                          "outcome": (w.get("outcome"), 300, None), "description": (w.get("description"), 600, None)})
        if head is None:
            return None
        item.update(head, frequency=w.get("frequency"), evidence=w.get("evidenceStatus"), quality=(w.get("quality") or {}).get("grade"))
        if timing.get("sampleCount"):
            item["typical_minutes"] = timing.get("averageMinutes")
            item["timed_runs"] = timing.get("sampleCount")
    steps, withheld = [], 0
    for i, s in enumerate(w.get("stages") or [], start=1):
        srefs = stage_refs(s)
        if not srefs or not srefs <= visible.keys():
            withheld += 1
            continue
        e = rel.entry({"name": (s.get("name"), 120, None), "does": (s.get("description"), 400, "text"), "apps": (s.get("apps") or [], 80, "app")})
        if e is None:
            continue
        if not full:  # a partial workflow's visible steps are derived from these moments
            for ref in srefs:
                rel.cite(visible[ref])
        st: dict = {"n": i, **e}
        if detail:
            proc = []
            for p in s.get("procedure") or []:
                quote = p.get("quote") if p.get("ref") in visible else None
                pe = rel.entry({"detail": (p.get("text"), 300, None), "quote": (quote, 300, "text"), "app": (p.get("app"), 80, "app")})
                if not pe or not pe.get("detail"):
                    continue
                if pe.get("quote"):
                    rel.cite(visible[p["ref"]], pe["quote"])
                pi: dict = {"kind": p["kind"], "detail": pe["detail"]}
                if "quote" in pe:
                    pi["quote"] = pe["quote"]
                if p.get("expired"):
                    pi["quote_expired"] = True
                if "time" in f and p.get("timestamp"):
                    pi["time"] = p.get("timestamp")
                if "app" in pe:
                    pi["app"] = pe["app"]
                proc.append(pi)
            st["procedure"] = proc
            if s.get("openQuestions"):
                st["open_questions"] = [x for x in (rel.put(q, 200) for q in s["openQuestions"]) if x]
        steps.append({k: v for k, v in st.items() if v not in (None, [])})
    if not steps and not full:
        return None
    if full and detail:
        for key, src in (("variations", "variations"), ("handoffs", "handoffs"), ("open_questions", "openQuestions"), ("limitations", "limitations")):
            item[key] = [x for x in (rel.put(v, 300) for v in w.get(src) or []) if x]
        item["bottlenecks"] = [{k: v for k, v in (("label", e.get("label")), ("type", b.get("type")), ("step", e.get("step")),
                                                  ("detail", e.get("detail"))) if v is not None}
                               for b in w.get("bottlenecks") or []
                               if (e := rel.entry({"label": (b.get("label"), 120, None), "step": (b.get("stage"), 120, None),
                                                   "detail": (b.get("detail"), 300, None)}))]
        if timing.get("runs") and "time" in f:
            item["timing"] = {"basis": "elapsed time between two verified moments, including pauses",
                              "average_minutes": timing.get("averageMinutes"), "min_minutes": timing.get("minMinutes"),
                              "max_minutes": timing.get("maxMinutes"),
                              "runs": [{"from": r["start"]["timestamp"], "to": r["end"]["timestamp"], **e} for r in timing["runs"]
                                       if (e := rel.entry({"what": (r.get("summary"), 200, None)})) is not None]}
        if w.get("userCorrection") and "text" in f:
            item["owner_notes"] = rel.put(w["userCorrection"], 800)
        item["variables"] = release_variables(w, visible, rel)
    if w.get("reviewStatus") != "reviewed":  # only the owner's assistant is ever given one (SEES_UNREVIEWED)
        item["review"] = NOT_REVIEWED_MARK
    if full:
        if w.get("evidenceExpired"):  # retention ended some quotes; the steps and timings they supported are kept
            item["evidence_expired"] = True
        for ref in vis:  # the summary is derived from these moments
            rel.cite(visible[ref])
    else:
        item["partial"] = True
        item["note"] = PARTIAL_NOTE
    item["steps"] = steps
    if withheld:
        item["steps_withheld"] = withheld
    return {k: v for k, v in item.items() if v not in (None, [], "")}


def label_session(workflows: list[dict], start: str, end: str, visible: dict) -> dict | None:
    """The catalog workflow a work session belongs to: one whose cited moments fall inside the session and are visible."""
    best, hits = None, 0
    for w in workflows:
        if w.get("archived"):
            continue
        refs = cited_refs(w)
        if not refs or not refs <= visible.keys():
            continue
        n = sum(1 for r in refs if start <= iso(visible[r].ts) <= end)
        if n > hits:
            best, hits = w, n
    return best
