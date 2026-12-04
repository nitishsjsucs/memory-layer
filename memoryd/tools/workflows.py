"""Tools that read the workflow catalog as an outside agent may see it: find_workflows and get_workflow.

Only workflows the owner reviewed are released, shaped by the caller's own scope (workflows/release.py): in full, only
the steps it could have read itself, or not at all. A held-back workflow is never named, only counted on the receipt.
"""

from __future__ import annotations

from collections import Counter

from ..gate import WITHHELD_NOTE, Call, Release
from ..workflows import release as wfrel
from .registry import Arg, Label, Tool

NOT_IN_ACCESS = "No workflow with that id is inside your access. Call find_workflows for the ids you can read."


def _view(call: Call):
    """The reviewed workflows, the moments they cite that this grant can see, the grant's window, and what was held."""
    gate, g = call.gate, call.grant
    start, end = gate.window(g, None)
    wfs, held = wfrel.releasable(gate.catalog.workflows(), call.client_id)  # reviewed only (the owner's assistant: all); held: {id: reason}
    return wfs, wfrel.visible_refs(gate.index, wfs, g, start, end, call.policy.ingest.exclude), (start, end), held


def find_workflows(call: Call, purpose: str, q=None, limit=None) -> dict:
    if call.admit(purpose, query=f"find_workflows {q or ''}").decision != "allow":
        return call.refuse()
    gate, g = call.gate, call.grant
    if gate.index is None or gate.catalog is None:
        return call.fail("memory_unavailable")
    wfs, visible, scope, held = _view(call)
    rel = Release(g)
    cap = min(limit or g.max_items, g.max_items)
    withheld = 0
    for w in wfs:
        if not wfrel.shown(w, visible):
            withheld += 1
            continue
        if q and not (wfrel.cited_refs(w) <= visible.keys() and wfrel.matches(w, q)):  # q matches whole workflows only
            continue
        if len(rel.items) >= cap:  # nothing is charged for what the cap leaves out
            rel.truncated = True
            continue
        item = wfrel.release_workflow(w, g, visible, rel, detail=False)
        if item is not None:  # None here: no room left in the budget (the release is truncated)
            rel.items.append(item)
    hidden = Counter({"outside_scope": withheld}) if withheld else Counter()
    hidden.update(held.values())
    derived = {"catalog_revision": gate.catalog.read()["revision"], "workflows": len(wfs), "released": len(rel.items)}
    note = (WITHHELD_NOTE if withheld else wfrel.NOT_REVIEWED_NOTE) if (withheld or held) else None
    return call.allow(rel, scope=scope, retrieval="derived", items_max=cap, withheld=hidden, derived=derived, note=note)


def get_workflow(call: Call, purpose: str, workflow_id: str) -> dict:
    if call.admit(purpose, query=f"get_workflow {workflow_id}").decision != "allow":
        return call.refuse()
    gate, g = call.gate, call.grant
    if gate.index is None or gate.catalog is None:
        return call.fail("memory_unavailable")
    wfs, visible, scope, held = _view(call)
    w = next((w for w in wfs if w["id"] == workflow_id), None)
    rel = Release(g)
    seen = w is not None and wfrel.shown(w, visible)
    item = wfrel.release_workflow(w, g, visible, rel, detail=True) if seen else None
    hidden = Counter()
    if not seen:  # the answer is the same either way: a held-back workflow is never confirmed to exist
        hidden["outside_scope" if w else held.get(workflow_id, "not_found")] = 1
    elif item is not None:
        rel.items = [item]
    derived = {"catalog_revision": gate.catalog.read()["revision"], "workflow": workflow_id}
    return call.allow(rel, scope=scope, retrieval="derived", items_max=1, withheld=hidden, derived=derived,
                      note=NOT_IN_ACCESS if not seen else None)


TOOLS = (
    Tool(
        name="find_workflows",
        description="The work the user repeats, as Memory Layer's workflow agents mapped and verified it: each workflow's trigger, outcome,\n"
                    "steps, how often it was seen and how long it takes. Use get_workflow for one in full. Shaped by your access.",
        summary="the work the user repeats (trigger, steps with verified quotes, timing, exceptions).",
        args=(Arg("purpose", str, "Why you need it, e.g. workflow_mapping. Must be a purpose you hold or can request.", required=True),
              Arg("q", str, "Optional words to match in a workflow's title, description, trigger or outcome."),
              Arg("limit", int, "Optional maximum number of workflows (your grant may allow fewer).", ge=1, le=20)),
        handler=find_workflows,
        labels=(Label("find workflows", "find workflows"),),
    ),
    Tool(
        name="get_workflow",
        description="One workflow in full: each step's procedure (actions, inputs, outputs, decisions, checks) with the verified source quote,\n"
                    "timing per run, variations, handoffs, bottlenecks, open questions, the user's own notes, and its variables: what\n"
                    "changes between runs, written {name} in the text. Use it to write a how-to, prepare to do the work, or automate it.",
        summary="one of those workflows in full.",
        args=(Arg("purpose", str, "Why you need it, e.g. workflow_mapping.", required=True),
              Arg("workflow_id", str, "An id from find_workflows.", required=True)),
        handler=get_workflow,
        labels=(Label("get workflow", "get workflow"),),
    ),
)
