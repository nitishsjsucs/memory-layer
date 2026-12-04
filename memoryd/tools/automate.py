"""The automation finder's own tool: automation_workspace (Automate my work).

Only the finder (ml_automate) may call it; every other agent never sees it and is refused with a receipt if it calls it
anyway. Two actions:
- context: the automations that exist (what they cover, whether their results have been failing or empty) and the
  reviewed workflows with memoryd's own count of the days and occasions their verified evidence shows. Text the finder
  or the owner wrote earlier (an automation's title and what it does) is masked through the finder's own release.
- propose: submit one proposal. memoryd checks it (memoryd/automate/proposal.py) and keeps it for the owner, or
  refuses it with the reason. Nothing is created: an automation exists only once the owner approves it in the console.

Each call leaves one receipt. A refusal's reason is memoryd's own text and never quotes the proposal, because the
receipt keeps it and receipts are never rewritten.
"""

from __future__ import annotations

from ..gate import Call, Release
from .registry import Arg, Label, Tool

PURPOSE = "find_automations"
FINDER = "ml_automate"
ACTIONS = ("context", "propose")


def automation_workspace(call: Call, action: str, proposal=None) -> dict:
    call.describe(action=action if action in ACTIONS else "unknown")
    if call.admit(PURPOSE, query=action if action in ACTIONS else "unknown", consume=False).decision != "allow":
        return call.refuse()
    svc = getattr(call.gate, "automations", None)
    if svc is None or call.gate.catalog is None:
        return call.fail("memory_unavailable")
    if action not in ACTIONS:
        return call.refuse("action_not_allowed", "action must be context or propose.")
    if action == "context":
        rel = Release(call.grant, budget=False)
        body = svc.finder_context(rel)
        rec = call.receipt("allow", call.res.reason, grant=call.res.grant_source, released=rel.released, masked=dict(rel.masked),
                           derived_from={"automations": [a["id"] for a in body["automations"]],
                                         "workflows": [w["workflow_id"] for w in body["reviewed_workflows"]], "chars": rel.chars})
        return {"ok": True, **body, "receipt_id": rec["seq"]}
    from ..automate import ProposalError

    try:
        p = svc.submit(proposal, call.token)
    except ProposalError as e:
        return call.fail("proposal_refused", str(e)[:600], f"Proposal refused, nothing was saved: {e}")
    rec = call.receipt("allow", "proposal_saved", grant=call.res.grant_source,
                       derived_from={"workflow_id": p["workflow_id"], "proposal_id": p["id"], "steps": p["steps"]})
    return {"ok": True, "proposal_id": p["id"], "receipt_id": rec["seq"],
            "message": "Saved for the owner to review in Memory Layer. Nothing is created until they approve it. End the run now "
                       "with one sentence saying what you proposed."}


TOOLS = (
    Tool(
        name="automation_workspace",
        description="Only for Memory Layer's automation finder. context: the automations that exist and how their results have been, "
                    "and the reviewed workflows with memoryd's count of days and occasions. propose: submit your one proposal; memoryd "
                    "checks it and keeps it for the owner, or tells you why it was refused. Nothing is created until the owner approves.",
        summary="the automation finder's context (existing automations, reviewed workflows) and its one proposal.",
        args=(Arg("action", str, "context or propose.", required=True),
              Arg("proposal", dict, "For propose: the proposal object, with the fields your instructions list.")),
        handler=automation_workspace,
        read_only=False,
        callers=frozenset({FINDER}),
        refusal=("not_the_automation_finder", "Only Memory Layer's automation finder uses this tool."),
        style="ok",
        labels=(Label("Reading the automations and reviewed workflows", "Reading the automations and reviewed workflows",
                      when=lambda a: a.get("action") == "context"),
                Label("Proposing an automation", "Proposing an automation", when=lambda a: a.get("action") == "propose"),
                Label("Automation workspace", "Automation workspace")),
    ),
)
