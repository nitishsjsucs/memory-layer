"""get_context: the most useful context for a task, in one call, inside the agent's access for one purpose.

Without it an agent has to know to call find_workflows, get_workflow, recent_activity and search_memory and stitch the
answers. get_context asks each of a few *parts* for its share and returns them side by side, each saying what it is,
where it came from and which tool gives more:

  workflows  the reviewed workflow or two that best match the task, shaped by the agent's own access exactly as
             find_workflows and get_workflow shape them (the same code: workflows/release.py)
  recent     what the user did in the last 24 hours that relates to the task, newest first
  memory     the moments most relevant to the task, best first, over the agent's whole window
  team       what teammates published that relates to the task (tools/team_context.py), only for a grant that
             includes team content

It is deterministic and local: matching uses the index's keyword and embedding search (the grant compiled into the
query, as for search_memory) and the catalog. No model.

One admission, one budget, one receipt. The grant's item and character budgets cover the whole answer. Each part may
spend at most its weighted share of what the parts before it left, so an earlier part can never starve a later one,
and a later part inherits whatever an earlier one did not need. Everything leaves through the call's one `Release`
(whole entries or none, masked, granted fields only), and the receipt lists every released reference once, with a
breakdown by part under `derived_from.parts`.

Adding a part (a teammate's published work, say) needs no change here: write a class with the `ContextPart` shape and
call `register(part)` from a module that memoryd imports at start-up. The part gets the admitted call, the task and the
window (`Ask`), the shared `Release` with its character share already applied, and its item share; it returns `Found`.
A part that only some grants may have defines `applies(ask)`; where it says no, the part is not in the answer at all
and takes no share of the budget.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Protocol

from ..db import iso
from ..gate import WITHHELD_NOTE, Call, Release
from ..index import keywords
from ..retrieval import Retrieved, RetrievalError
from ..workflows import release as wfrel
from ..workflows.evidence import stage_refs
from .registry import Arg, Label, Tool
from .workflows import _view as workflow_view

RECENT = timedelta(hours=24)
_WORD = re.compile(r"[a-z0-9_.:/-]{2,}")  # the index's keyword shape (index.keywords)
POOL = 40  # candidates one search returns: enough to rank, de-duplicate across parts and match workflows


# ---------------------------------------------------------------------------------------------- the part interface
@dataclass
class Ask:
    """What every part reads from: the admitted call (gate, grant, policy), the task, the answer's window, and the
    moments earlier parts already released (so no moment is given twice)."""

    call: Call
    task: str
    start: datetime
    end: datetime
    seen: set[str] = field(default_factory=set)
    _searches: dict = field(default_factory=dict)

    @property
    def gate(self):
        return self.call.gate

    @property
    def grant(self):
        return self.call.grant

    def related(self, start: datetime, end: datetime) -> Retrieved:
        """The task searched inside the grant over [start, end], best first (keywords and, when on, embeddings). One
        search per window per call. Raises RetrievalError when memory cannot be read."""
        key = (start, end)
        if key not in self._searches:
            g = self.grant
            self._searches[key] = self.gate.retriever.retrieve(g, self.task, start, end, self.call.policy.ingest.exclude, POOL)
        return self._searches[key]


@dataclass
class Found:
    """One part's answer: entries already released through the shared Release (so masked, granted fields only, and
    charged), whether anything was left out, counts for the owner, and one fixed line for the agent when needed."""

    items: list[dict] = field(default_factory=list)
    truncated: bool = False
    withheld: Counter = field(default_factory=Counter)  # moments matched but outside the scope, by reason (receipt only)
    withheld_capped: bool = False  # counting stopped at the index's cap: "at least"
    derived: dict = field(default_factory=dict)  # ids and counts for the receipt's breakdown; never content
    fields: dict = field(default_factory=dict)  # fixed facts for the agent (the part's window), never memory content
    note: str | None = None


class ContextPart(Protocol):
    name: str  # the part's key in the answer and in the receipt's breakdown
    what: str  # one line for the agent: what this part is
    source: str  # one line for the agent: where it came from
    follow_up: str  # the tool that gives more of it
    weight: int  # its share of the budget, relative to the other parts
    max_items: int | None  # the most entries it ever wants (None: as many as its share allows)

    def gather(self, ask: Ask, rel: Release, items: int) -> Found:
        """Release at most `items` entries through `rel` (its character share is already applied: an entry that does
        not fit is refused by `rel`). Cite every moment drawn on (`rel.cite`, or `rel.moment` which cites)."""
        ...

    # Optional: `applies(ask) -> bool`, whether this call's grant may have the part at all (see `_parts`).


PARTS: list[ContextPart] = []


def register(part: ContextPart) -> ContextPart:
    """Add a part to every get_context answer, after the ones already registered."""
    for attr in ("name", "what", "source", "follow_up"):
        if not str(getattr(part, attr, "") or "").strip():
            raise ValueError(f"a context part needs {attr}")
    if part.name in {p.name for p in PARTS}:
        raise ValueError(f"context part {part.name} is registered twice")
    if int(part.weight) < 1:
        raise ValueError(f"context part {part.name}: weight must be at least 1")
    PARTS.append(part)
    return part


# ---------------------------------------------------------------------------------------------- the shared budget
class SharedRelease(Release):
    """The call's one Release, divided between the parts: `share` lets one part spend at most some characters of what is
    left, and remembers which part cited which moment (for the receipt's breakdown)."""

    def __init__(self, g):
        super().__init__(g)
        self.current: str | None = None
        self.part_truncated = False  # whether the last part's share left something out
        self.by_part: dict[str, dict[str, int]] = defaultdict(dict)

    def cite(self, m, text: str | None = None, chars: int = 0) -> None:
        super().cite(m, text, chars)
        refs = self.by_part[self.current or ""]
        refs[m.ref] = refs.get(m.ref, 0) + len(text or "") + chars

    @contextmanager
    def share(self, name: str, chars: int):
        """While open, at most `chars` more characters can be charged; `truncated` covers this part alone."""
        left, was = self.left, self.truncated
        cap = min(left, chars) if left is not None else chars
        self.left, self.truncated, self.current = cap, False, name
        try:
            yield
        finally:
            spent = cap - (self.left or 0)
            self.part_truncated = self.truncated
            self.left = (left - spent) if left is not None else None
            self.truncated, self.current = was or self.truncated, None


class Shares:
    """Divides a budget between parts in order: each may take its weighted share of what the parts before it left. So
    every part gets at least its share of the whole, and later parts inherit what earlier ones did not use. With
    `floor_one`, each part is offered at least one (items) while there are enough for the parts still to come."""

    def __init__(self, total: int, weights: list[int], floor_one: bool = False):
        self.left, self.weights, self.floor_one, self.i = total, weights, floor_one, 0

    def offer(self) -> int:
        rest = self.weights[self.i:]
        n = (self.left * rest[0]) // sum(rest)
        later = len(rest) - 1
        if self.floor_one and self.left > later:  # enough for one each: at least one, and never a later part's last
            n = min(max(n, 1), self.left - later)
        return max(0, min(n, self.left))

    def take(self, used: int) -> None:
        self.left -= used
        self.i += 1


# ---------------------------------------------------------------------------------------------- the three parts
class WorkflowsPart:
    name = "workflows"
    what = ("Reviewed workflows that best match the task: work the user repeats, each step verified against their own captures. "
            "shape full is what get_workflow gives (procedure and quotes); outline is what find_workflows gives.")
    source = "The workflow catalog (only workflows the user reviewed), shaped by your access as find_workflows and get_workflow shape it."
    follow_up = "get_workflow"
    weight = 2
    max_items = 2

    def gather(self, ask: Ask, rel: Release, items: int) -> Found:
        gate = ask.gate
        if gate.catalog is None or not items:
            return Found()
        wfs, visible, _scope, held = workflow_view(ask.call)  # reviewed only; the moments they cite this grant can see
        hits = {c.moment.ref for c in ask.related(ask.start, ask.end).hits}
        words = keywords(ask.task)
        ranked, outside = [], 0
        for order, w in enumerate(wfs):
            if not wfrel.shown(w, visible):
                outside += 1
                continue
            score = _match(w, visible, words, hits)
            if _related(score):
                ranked.append((score, -order, w))
        ranked.sort(key=lambda r: (r[0], r[1]), reverse=True)
        found = Found(derived={"catalog_revision": gate.catalog.read()["revision"], "workflows": [], "matched": len(ranked)})
        g = ask.grant
        for n, (_, _, w) in enumerate(ranked[:items]):
            detail = n == 0 and _fits(w, g, visible, rel.left)  # the best match in full when it fits whole
            item = wfrel.release_workflow(w, g, visible, rel, detail=detail)
            if item is None:  # no room left in this part's share
                continue
            item["shape"] = "full" if detail else "outline"
            found.items.append(item)
            found.derived["workflows"].append(w["id"])
        found.truncated = len(ranked) > items
        if outside:
            found.derived["outside_scope"] = outside
        if held:
            found.derived["not_reviewed"] = len(held)
        found.note = WITHHELD_NOTE if outside else wfrel.NOT_REVIEWED_NOTE if held else None
        return found


def _match(w: dict, visible: dict, words: list[str], hits: set[str]) -> tuple[int, int]:
    """How well a workflow matches the task, from what this agent could have read of it only (a workflow it sees in part
    is matched on its visible steps, never on the title it may not see): the task's words found in its text (a word
    matches a token it starts, so "refund" finds "refunds"), then how many of the task's search hits it cites."""
    full = wfrel.cited_refs(w) <= visible.keys()
    text = [w.get(k) for k in ("title", "description", "trigger", "outcome")] if full else []
    cited = set()
    for s in w.get("stages") or []:
        refs = stage_refs(s)
        if refs and refs <= visible.keys():
            text += [s.get("name"), s.get("description")]
            cited |= {visible[r].ref for r in refs}
    if full:
        cited |= {visible[r].ref for r in wfrel.cited_refs(w)}
    tokens = set(_WORD.findall(" ".join(t for t in text if isinstance(t, str)).lower()))
    said = sum(1 for k in words if any(t == k or (len(k) >= 3 and t.startswith(k)) for t in tokens))
    return said, len(cited & hits)


def _related(score: tuple[int, int]) -> bool:
    """A workflow is offered when the task names it, or when it cites more than one of the task's search hits (one shared
    moment, such as a pull request that mentions the task's word, is not enough)."""
    said, shared = score
    return said >= 1 or shared >= 2


def _fits(w: dict, g, visible: dict, left: int | None) -> bool:
    """Whether the workflow in full (get_workflow's shape) fits whole in `left` characters: tried on a scratch Release,
    so nothing is charged or cited."""
    trial = Release(g)
    trial.left = left
    out = wfrel.release_workflow(w, g, visible, trial, detail=True)
    return out is not None and not trial.truncated


class _MomentsPart:
    """Moments from the task's search: released whole through the shared Release, each once across parts."""

    def pick(self, ask: Ask, r: Retrieved) -> list:
        raise NotImplementedError

    def window(self, ask: Ask) -> tuple[datetime, datetime]:
        return ask.start, ask.end

    def gather(self, ask: Ask, rel: Release, items: int) -> Found:
        lo, hi = self.window(ask)
        found = Found(fields={"from": iso(lo), "to": iso(hi)})
        if lo >= hi:
            return found
        r = ask.related(lo, hi)
        cands = [c for c in self.pick(ask, r) if c.moment.ref not in ask.seen]
        for c in cands[:items]:
            item = rel.moment(c.moment, c.text)
            if item is None:  # no room left in this part's share
                found.truncated = True
                break
            found.items.append(item)
        found.truncated = found.truncated or len(cands) > items
        found.derived = {"matched": len(cands)}
        return found


class RecentPart(_MomentsPart):
    name = "recent"
    what = "What the user did recently (the last 24 hours at most; from and to give the window) that relates to the task, newest first."
    source = "Memory: your search for the task over the last 24 hours of your access window."
    follow_up = "recent_activity"
    weight = 1
    max_items = None

    def window(self, ask: Ask) -> tuple[datetime, datetime]:
        return max(ask.start, ask.end - RECENT), ask.end

    def pick(self, ask: Ask, r: Retrieved) -> list:
        return sorted(r.hits, key=lambda c: c.moment.ts, reverse=True)


class MemoryPart(_MomentsPart):
    name = "memory"
    what = "The moments in memory most relevant to the task, best first (a moment an earlier part already gave or quoted is left out)."
    source = "Memory: your search for the task (keywords and meaning) over your whole access window."
    follow_up = "search_memory"
    weight = 1
    max_items = None

    def pick(self, ask: Ask, r: Retrieved) -> list:
        return r.hits

    def gather(self, ask: Ask, rel: Release, items: int) -> Found:
        found = super().gather(ask, rel, items)
        r = ask.related(ask.start, ask.end)  # the whole window: its withheld count covers every moment part
        found.withheld, found.withheld_capped = Counter(r.withheld), r.withheld_capped
        if r.withheld:
            found.note = WITHHELD_NOTE
        return found


register(WorkflowsPart())
register(RecentPart())
register(MemoryPart())


# ---------------------------------------------------------------------------------------------- the tool
def _gather(ask: Ask, rel: SharedRelease, parts: list[ContextPart]) -> list[tuple[ContextPart, Found, int]]:
    """Each part in turn, within its share of the items and characters the parts before it left. Returns each part
    with what it found and the characters it spent. A moment one part gave or quoted is not given again by a later one."""
    items = Shares(rel.g.max_items, [p.weight for p in parts], floor_one=True)
    chars = Shares(rel.g.max_chars, [p.weight for p in parts])
    out = []
    for p in parts:
        n = items.offer() if p.max_items is None else min(items.offer(), p.max_items)
        before = rel.left
        with rel.share(p.name, chars.offer()):
            found = p.gather(ask, rel, n)
        found.truncated = found.truncated or rel.part_truncated
        spent = before - rel.left
        items.take(len(found.items))
        chars.take(spent)
        ask.seen |= {ref for ref, size in rel.by_part.get(p.name, {}).items() if size}
        out.append((p, found, spent))
    return out


def _parts(ask: Ask) -> list[ContextPart]:
    """The parts this call's grant may have: every registered part, less any whose `applies` says no."""
    return [p for p in PARTS if getattr(p, "applies", None) is None or p.applies(ask)]


def get_context(call: Call, task: str, purpose: str, time_range=None) -> dict:
    if call.admit(purpose, query=task).decision != "allow":
        return call.refuse()
    gate, g = call.gate, call.grant
    if gate.index is None:
        return call.fail("memory_unavailable")
    lo, hi = gate.window(g, time_range)
    ask, rel = Ask(call, task, lo, hi), SharedRelease(g)
    try:
        done = _gather(ask, rel, _parts(ask))
    except RetrievalError as e:
        return call.fail(e.reason, str(e))
    answer, breakdown, withheld = [], {}, Counter()
    for p, found, spent in done:
        part = {"part": p.name, "what": p.what, "source": p.source, "follow_up": p.follow_up, **found.fields,
                "items": found.items, "truncated": found.truncated}
        answer.append({**part, "note": found.note} if found.note else part)
        breakdown[p.name] = {"items": len(found.items), "chars": spent, "truncated": found.truncated,
                             "released": [{"ref": ref, "chars": size} for ref, size in rel.by_part.get(p.name, {}).items()],
                             **found.derived}
        withheld.update(found.withheld)
    rel.items = [i for _, found, _ in done for i in found.items]  # counted against the item budget
    rel.truncated = rel.truncated or any(found.truncated for _, found, _ in done)
    out = call.allow(rel, scope=(lo, hi), retrieval=getattr(gate.retriever, "mode", "index"), items_max=g.max_items,
                     withheld=withheld, at_least=any(found.withheld_capped for _, found, _ in done), derived={"parts": breakdown})
    out.pop("items", None)  # the entries are in their parts
    out["parts"] = answer
    return out


TOOLS = (
    Tool(
        name="get_context",
        description="The context a task needs, in one call, inside your access for one purpose: the reviewed workflows that best match\n"
                    "the task (shaped by your access, the best one in full when it fits), what the user did in the last 24 hours that\n"
                    "relates to it, and the most relevant moments from memory; when your access includes team content, also what\n"
                    "teammates published that relates to it. Each part says what it is, where it came from and which tool gives more.\n"
                    "Start here; follow up with get_workflow, recent_activity, search_memory or team_context.",
        summary="start here: the context a task needs in one call (matching workflows, related recent activity, the most relevant moments).",
        args=(Arg("task", str, "What you are about to do, in plain words, e.g. 'refund an order that arrived damaged'.", required=True,
                  max_length=500),
              Arg("purpose", str, "Why you need it, e.g. coding_help or workflow_mapping. Must be a purpose you hold or can request.",
                  required=True),
              Arg("time_range", str, "Optional: last_hour, today, last_24h or last_7d. Narrows the moments; never widens your access.")),
        handler=get_context,
        labels=(Label("Getting context for “{task}”", "Getting context", cut=50),),
    ),
)
