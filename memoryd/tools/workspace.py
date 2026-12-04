"""The workflow agents' workspace tool: shared drafts, handoffs, checkpoints and the catalog they publish to.

Only Memory Layer's own workflow agents may call it (one client per role); every other agent never sees it in its tool
list and is refused with a receipt if it calls it anyway. Each role may take only its own actions.

What it returns goes to a workflow agent and so to the model: every string is masked with the agent's redaction (the
quotes were verified against masked text, so they are unchanged; prose an agent wrote is masked too), and the receipt
lists every moment the answer cites, with the size of the quote released from it (0 for a bare reference). Reads and
writes are not charged to the character budget: this is the agents' own working state, not a read of memory.
"""

from __future__ import annotations

from ..db import iso
from ..gate import Call, Release
from ..workflows.agents import client_id
from ..workflows.catalog import CatalogError
from ..workflows.evidence import EvidenceError, Resolver, contains_quote
from ..workflows.workspace import TASKS, Change
from .registry import Arg, Label, Tool, has

PURPOSE = "workflow_mapping"
WORKFLOW_AGENTS = {client_id(t): t for t in TASKS}  # one registered client per role, so every read and write names its role
ACTIONS = {"discover": {"context", "checkpoint", "handoff", "finish", "start", "propose"},
           "deepen": {"context", "checkpoint", "handoff", "finish"},
           "review": {"context", "checkpoint", "handoff", "finish", "reject", "publish"},
           "maintain": {"context", "checkpoint", "handoff", "finish", "propose"}}
IDS = frozenset({"id", "draft_id", "workflowId"})  # returned identifiers stay byte for byte (replay maps them)


def _masked(v, rel: Release, key: str | None = None):
    if isinstance(v, dict):
        return {k: _masked(x, rel, k) for k, x in v.items()}
    if isinstance(v, list):
        return [_masked(x, rel) for x in v]
    if isinstance(v, str) and key not in IDS:
        return rel.put(v) or v  # put returns None only for an empty string
    return v


def _citations(v):
    """Every {timestamp, app, ...} object in an answer, wherever it sits (drafts, saved workflows, timing runs)."""
    if isinstance(v, dict):
        if "timestamp" in v and "app" in v:
            yield v
        for x in v.values():
            yield from _citations(x)
    elif isinstance(v, list):
        for x in v:
            yield from _citations(x)


def _cite(answer: dict, rel: Release, resolver: Resolver) -> None:
    """List on the receipt each moment the answer cites that this agent can read, with the quote's size."""
    for c in _citations(answer):
        points = resolver.points(c.get("timestamp"), c.get("app"), counted=False)
        if not points:
            continue
        quote = c.get("quote") if isinstance(c.get("quote"), str) else None
        p = next((p for p in points if quote and contains_quote(p.detail, quote)), points[0])
        rel.cite(p.moment, quote)


def workflow_workspace(call: Call, action: str, expected_revision=None, catalog_revision=None, draft_id=None, workflow_id=None,
                       assignee=None, payload=None, note=None) -> dict:
    call.describe(action=action, draft_id=draft_id or None, workflow_id=workflow_id or None)
    if call.admit(PURPOSE, query=action, consume=False).decision != "allow":
        return call.refuse()
    gate, task = call.gate, WORKFLOW_AGENTS[call.client_id]
    if gate.catalog is None or gate.index is None:
        return call.refuse("memory_unavailable")
    if action not in ACTIONS[task]:
        return call.refuse("action_not_allowed", f"{task} cannot {action}. Your actions: {sorted(ACTIONS[task])}.")
    cat, g = gate.catalog, call.grant
    lo, hi = gate.window(g, None)
    resolver = Resolver(gate.index, g, lo, hi, call.policy.ingest.exclude)
    try:
        if action == "context":
            result = cat.context(task, draft_id, workflow_id, resolver)
        elif action == "start":
            result = cat.start(task)
        elif action == "publish":
            if expected_revision is None or catalog_revision is None or not draft_id:
                raise CatalogError("publish needs draft_id, expected_revision and catalog_revision from the latest context.")
            result = cat.publish(draft_id, expected_revision, catalog_revision, note or "", resolver, payload)
        elif action == "finish" and task == "review":
            if expected_revision is None or catalog_revision is None:
                raise CatalogError("Review's finish needs expected_revision and catalog_revision from the latest context.")
            result = cat.finish_review(expected_revision, catalog_revision, note or "")
        else:
            if expected_revision is None:
                raise CatalogError("expected_revision is required for this write. Copy revision from the latest context or remaining "
                                   "state and include it in the call. No changes were saved.")
            result = cat.apply(task, Change(action, expected_revision, draft_id, assignee, payload, note or ""))
    except (CatalogError, EvidenceError) as e:
        return call.fail("workspace_refused", str(e)[:600], f"Workflow operation failed: {e}")
    extra = {}
    if action == "publish":
        extra["derived_from"] = {"verified_references": result.get("verifiedReferences"), "workflow_id": result.get("workflowId")}
    if action != "context":
        result = {**result, "remaining": cat.remaining(task)}
    rel = Release(g, budget=False)
    result = _masked(result, rel)
    _cite(result, rel, resolver)
    rec = call.receipt("allow", call.res.reason, grant=call.res.grant_source, released=rel.released, masked=dict(rel.masked), **extra)
    return {"ok": True, **result, "observedAt": iso(gate.clock()), "receipt_id": rec["seq"]}


def _on(action: str, *named: str):
    """A label condition: this action, with every named argument given."""
    return lambda a: a.get("action") == action and has(*named)(a)


def _same(text: str, action: str, *named: str) -> Label:
    """A label with no content: it stays as it is after Forget."""
    return Label(text, text, when=_on(action, *named))


LABELS = (
    _same("Reading a draft", "context", "draft_id"),
    _same("Reading a saved workflow", "context", "workflow_id"),
    _same("Reading the workspace", "context"),
    _same("Starting the discovery cycle", "start"),
    # a write names its draft by the title the agent gave it: the “title” goes after Forget, "a draft" stays
    Label("Proposing “{payload.title}” → {assignee}", "Proposing a draft → {assignee}", when=_on("propose", "payload.title")),
    _same("Proposing → {assignee}", "propose"),
    Label("Handing “{payload.title}” to {assignee}", "Handing a draft to {assignee}", when=_on("handoff", "payload.title")),
    _same("Handing to {assignee}", "handoff"),
    Label("Publishing “{payload.title}”", "Publishing a draft", when=_on("publish", "payload.title")),
    _same("Publishing a draft", "publish"),
    _same("Rejecting a draft", "reject"),
    _same("Saving research notes", "checkpoint"),
    _same("Finishing", "finish"),
    Label("{action}", "{action}", when=has("action")),
    Label("Workspace", "Workspace"),
)

TOOLS = (
    Tool(
        name="workflow_workspace",
        description="Only for Memory Layer's own workflow agents: read shared drafts and the catalog, hand a draft to another agent, publish a\n"
                    "reviewed draft (every citation is verified), or finish your role. All writes return a durable receipt and what remains.",
        summary="the workflow agents' shared drafts, handoffs and publishing (your role decides which actions).",
        args=(Arg("action", str, "One of: context, start, propose, handoff, checkpoint, reject, publish, finish (your role decides which).", required=True),
              Arg("expected_revision", int, "Required for every write except start: revision from the latest context or remaining state."),
              Arg("catalog_revision", int, "Required for publish and Review's finish: catalogRevision from the latest context."),
              Arg("draft_id", str, "With context: read this draft in full. For writes: the draft to change."),
              Arg("workflow_id", str, "With context: read one saved workflow in full."),
              Arg("assignee", str, "For propose or handoff: discover, deepen, review or maintain."),
              Arg("payload", dict, "For propose or handoff: the draft (research notes are valid). handoff replaces the payload. "
                                   "publish needs ONE workflow object matching outputContract; omit it to publish the stored draft."),
              Arg("note", str, "Required for writes: the evidence decision, a specific question for the next agent, or what was checked.")),
        handler=workflow_workspace,
        read_only=False,
        callers=frozenset(WORKFLOW_AGENTS),
        refusal=("not_a_workflow_agent", "Only Memory Layer's own workflow agents use the workflow workspace."),
        style="ok",
        labels=LABELS,
    ),
)
