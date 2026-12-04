"""Tools about the caller's own access: my_access and request_access. They release no memory, but each call is
receipted like any other (who asked, for what, and what was decided)."""

from __future__ import annotations

from ..consent import RETRY_AFTER_S
from ..gate import Call
from ..policy import describe_access
from .registry import Arg, Label, Tool


def request_access(call: Call, purpose: str, reason=None) -> dict:
    """Ask the user for a purpose up front, without searching. The reason is shown to the user as the agent's words."""
    res = call.admit(purpose, reason=reason, consume=False)
    rec = call.receipt(res.decision, res.reason, grant=res.grant_source, **({"consent_id": res.consent["id"]} if res.consent else {}))
    if res.decision == "allow":
        return {"decision": "allow", "reason": res.reason, "message": "You already have access for this purpose; call search_memory.",
                "access": describe_access(res.grant, call.policy.purposes.get(purpose, "")), "receipt_id": rec["seq"]}
    out = {"decision": "consent_pending" if res.decision == "pending" else "deny", "reason": res.reason,
           "message": call.message(res.reason), "receipt_id": rec["seq"]}
    if res.decision == "pending":
        out.update(consent_id=res.consent["id"], retry_after_s=RETRY_AFTER_S, request_expires_at=res.consent["request_expires_at"])
    return out


def my_access(call: Call) -> dict:
    res = call.admit()
    call.receipt(res.decision, res.reason)
    if not call.allowed:
        return {"decision": "deny", "reason": res.reason, "message": call.message(res.reason)}
    gate, policy, cid = call.gate, call.policy, call.client_id
    now = gate.clock()
    access = [{**a, "via": "policy"} for a in policy.access_for(cid)]
    for c in gate.ledger.consent.active_for(cid, now):
        g = gate.ledger.consent.grant_of(c)
        access.append({**describe_access(g, policy.purposes.get(c["purpose"], "")), "via": "consent",
                       "expires_at": c["expires_at"], "uses_left": c["uses_left"]})
    held = {a["purpose"] for a in access}
    can_request = [{"purpose": p, "description": policy.purposes.get(p, "")} for p in sorted(policy.consent_grants) if p not in held]
    return {"agent": cid, "policy_version": policy.version, "paused": gate.ledger.pause.is_paused(now),
            "access": access, "can_request": can_request, "default": "deny"}


TOOLS = (
    Tool(
        name="my_access",
        description="List the purposes this agent holds (standing or temporary), what each allows, and which purposes it can request.",
        summary="the purposes you hold, what each allows, and which you can request.",
        args=(),
        handler=my_access,
        labels=(Label("my access", "my access"),),
    ),
    Tool(
        name="request_access",
        description="Ask the user for access to a purpose before searching. They decide in Memory Layer, outside this chat; then call search_memory.",
        summary="ask the user for a purpose, with one short reason shown to them as your words.",
        args=(Arg("purpose", str, "The purpose you need, from my_access's can_request list.", required=True),
              Arg("reason", str, "One short sentence for the user on why you need it (shown to them as your words).", max_length=200)),
        handler=request_access,
        read_only=False,
        labels=(Label("request access", "request access"),),
    ),
)
