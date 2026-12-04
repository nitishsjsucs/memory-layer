"""The owner's assistant's one write: refine_workflow, which records a proposal and changes nothing.

Only the assistant's own client (ml_assistant) may call it; every other agent never sees it in its tool list and is
refused with a receipt if it calls it anyway. The assistant service (memoryd/assistant/) decides whether a proposal
may be recorded now: only during a feedback conversation, only for the workflow that conversation is about, not on its
opening turn, at most one per answer. The workflow itself changes only when the owner presses Apply in the panel.

The service is found through the gate it was attached to (`attach`), so the gate holds no reference to the runtime and
a tool call never reaches a service of another runtime.
"""

from __future__ import annotations

import weakref
from typing import Callable

from ..gate import Call
from .registry import Arg, Label, Tool

PURPOSE = "owner_assistant"
CLIENT = "ml_assistant"
FIELDS = ("title", "description", "trigger", "outcome")
LEARNING_MAX, CHANGE_MAX = 1000, 2000

# A proposer gets (workflow_id, learning, changes) and returns the recorded proposal, or raises ValueError with the
# reason the owner's assistant may not propose now.
Proposer = Callable[[str, str, dict], dict]
_PROPOSERS: dict[int, tuple[weakref.ref, weakref.WeakMethod]] = {}


def attach(gate, proposer) -> None:
    """Let refine_workflow calls through `gate` record their proposals with `proposer` (a bound method)."""
    _PROPOSERS[id(gate)] = (weakref.ref(gate), weakref.WeakMethod(proposer))


def _proposer(gate) -> Proposer | None:
    held = _PROPOSERS.get(id(gate))
    if held is None or held[0]() is not gate:
        return None
    return held[1]()


def refine_workflow(call: Call, workflow_id: str, learning: str, changes=None) -> dict:
    call.describe(workflow_id=workflow_id or None)
    if call.admit(PURPOSE, query=f"refine_workflow {workflow_id}", consume=False).decision != "allow":
        return call.refuse()
    propose = _proposer(call.gate)
    if propose is None:
        return call.fail("assistant_unavailable", message="The assistant is not running in this memoryd.")
    try:
        p = propose(workflow_id, learning, changes or {})
    except ValueError as e:
        return call.refuse("proposal_refused", str(e))
    # Nothing from memory is released: the answer names the proposal, and the receipt says what was proposed (field
    # names and sizes), never the text.
    rec = call.receipt("allow", call.res.reason, grant=call.res.grant_source, proposal_id=p["id"],
                       derived_from={"workflow_id": workflow_id, "learning_chars": len(p["learning"]),
                                     "changes": sorted(p["changes"])})
    return {"decision": "allow", "reason": call.res.reason, "proposal_id": p["id"],
            "message": "Recorded as a proposal. The owner sees its exact text in the panel and applies or dismisses it; "
                       "nothing has changed yet.", "receipt_id": rec["seq"]}


TOOLS = (
    Tool(
        name="refine_workflow",
        description="Only for the owner's assistant, in a feedback conversation about one workflow: propose one concise durable learning\n"
                    "from the owner's explicit answers, and at most small changes to the workflow's title, description, trigger or\n"
                    "outcome. It records a proposal; nothing changes until the owner applies it. Never on the opening turn.",
        summary="propose a learning and small text changes for the workflow under feedback (the owner applies or dismisses it).",
        args=(Arg("workflow_id", str, "The id of the workflow this feedback conversation is about.", required=True, max_length=80),
              Arg("learning", str, "One concise, durable learning from the owner's own words, for the workflow agents to keep.",
                  required=True, max_length=LEARNING_MAX),
              Arg("changes", dict, "Optional: new text for any of title, description, trigger, outcome; only what the owner's "
                                   "answer supports. Leave empty when the learning needs no visible edit.")),
        handler=refine_workflow,
        read_only=False,
        callers=frozenset({CLIENT}),
        refusal=("not_the_assistant", "Only the owner's assistant in Memory Layer proposes workflow changes."),
        labels=(Label("Proposing a change to the workflow", "Proposing a change to the workflow"),),
    ),
)
