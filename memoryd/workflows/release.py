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


def releasable(workflows: list[dict]) -> tuple[list[dict], dict[str, str]]:
    """The workflows an outside agent may be shown at all, and the ids held back with their reason (for the receipt's
    counts only: a held-back workflow is never named to the agent)."""
    out, held = [], {}
    for w in workflows:
        if w.get("archived"):
            continue
        if w.get("reviewStatus") != "reviewed":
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


def release_variables(w: dict, g: Grant, visible: dict, put, cite) -> list[dict]:
    """The owner's variables for an agent that sees the whole workflow (see the module docstring)."""
    out = []
    for v in w.get("variables") or []:
        name = put(v.get("name"), 100)
        if not name:
            continue
        item: dict = {"name": name, "kind": v.get("kind"), "description": put(v.get("description"), 300),
                      "used_in": [vm.label(p) for p in vm.uses(w, v["name"])]}
        if "text" in g.fields:
            examples = []
            for e in v.get("examples") or []:
                src = [x.get("ref") for x in e.get("sources") or []]
                if not e.get("value") or not src or not all(r in visible for r in src):
                    continue
                value = put(e["value"], 200)
                if value:
                    cite(visible[src[0]], value)
                    for r in src[1:]:
                        cite(visible[r], None)
                    examples.append(value)
            item["examples"] = examples
        out.append({k: x for k, x in item.items() if x not in (None, [], "")})
    return out


def matches(w: dict, q: str | None) -> bool:
    if not q:
        return True
    hay = " ".join(str(w.get(k) or "") for k in ("title", "description", "trigger", "outcome")).lower()
    return all(t in hay for t in q.lower().split())


def release_workflow(w: dict, g: Grant, visible: dict, put, cite, *, detail: bool) -> dict | None:
    """One workflow for one agent, or None when none of it is inside the agent's scope."""
    refs = cited_refs(w)
    vis = refs & visible.keys()
    if not vis:
        return None
    full = vis == refs
    f = set(g.fields)
    steps, withheld = [], 0
    for i, s in enumerate(w.get("stages") or [], start=1):
        srefs = stage_refs(s)
        if not srefs or not srefs <= visible.keys():
            withheld += 1
            continue
        if not full:  # a partial workflow's visible steps are derived from these moments
            for ref in srefs:
                cite(visible[ref], None)
        st: dict = {"n": i, "name": put(s.get("name"), 120)}
        if "text" in f:
            st["does"] = put(s.get("description"), 400)
        if "app" in f and s.get("apps"):
            st["apps"] = s["apps"]
        if detail:
            proc = []
            for p in s.get("procedure") or []:
                item: dict = {"kind": p["kind"], "detail": put(p.get("text"), 300)}
                if "text" in f:
                    item["quote"] = put(p.get("quote"), 300) if p.get("ref") in visible else None
                    if item["quote"]:
                        cite(visible[p["ref"]], item["quote"])
                if p.get("expired"):
                    item["quote_expired"] = True
                if "time" in f:
                    item["time"] = p.get("timestamp")
                if "app" in f:
                    item["app"] = p.get("app")
                if item.get("detail"):
                    proc.append({k: v for k, v in item.items() if v})
            st["procedure"] = proc
            if s.get("openQuestions"):
                st["open_questions"] = [x for x in (put(q, 200) for q in s["openQuestions"]) if x]
        steps.append({k: v for k, v in st.items() if v not in (None, [])})
    if not steps and not full:
        return None
    timing = w.get("timing") or {}
    item: dict = {"id": w["id"]}
    if full:
        item.update(workflow=put(w.get("title"), 160), trigger=put(w.get("trigger"), 300), outcome=put(w.get("outcome"), 300),
                    description=put(w.get("description"), 600), frequency=w.get("frequency"),
                    evidence=w.get("evidenceStatus"), quality=(w.get("quality") or {}).get("grade"))
        if timing.get("sampleCount"):
            item["typical_minutes"] = timing.get("averageMinutes")
            item["timed_runs"] = timing.get("sampleCount")
        if detail:
            item["variations"] = [x for x in (put(v, 300) for v in w.get("variations") or []) if x]
            item["handoffs"] = [x for x in (put(v, 300) for v in w.get("handoffs") or []) if x]
            item["open_questions"] = [x for x in (put(v, 300) for v in w.get("openQuestions") or []) if x]
            item["limitations"] = [x for x in (put(v, 300) for v in w.get("limitations") or []) if x]
            item["bottlenecks"] = [{"label": put(b.get("label"), 120), "type": b.get("type"), "step": b.get("stage"),
                                    "detail": put(b.get("detail"), 300)} for b in w.get("bottlenecks") or []]
            if timing.get("runs") and "time" in f:
                item["timing"] = {"basis": "elapsed time between two verified moments, including pauses",
                                  "average_minutes": timing.get("averageMinutes"), "min_minutes": timing.get("minMinutes"),
                                  "max_minutes": timing.get("maxMinutes"),
                                  "runs": [{"from": r["start"]["timestamp"], "to": r["end"]["timestamp"], "what": put(r.get("summary"), 200)}
                                           for r in timing["runs"]]}
            if w.get("userCorrection") and "text" in f:
                item["owner_notes"] = put(w["userCorrection"], 800)
            item["variables"] = release_variables(w, g, visible, put, cite)
        if w.get("evidenceExpired"):  # retention ended some quotes; the steps and timings they supported are kept
            item["evidence_expired"] = True
        for ref in vis:  # the summary is derived from these moments
            cite(visible[ref], None)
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
