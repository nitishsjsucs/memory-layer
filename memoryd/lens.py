"""The owner's lens: what one agent would get for one purpose, shown to the owner before (or instead of) asking.

A dry run of the same path an agent's call takes: the same grant (a standing one, an approved consent, or the template a
request would show), the same search and the same `Release` (masked, granted fields only, within the budget), so the
items are exactly what the agent would receive. It writes no receipt and asks nobody. The overlay classifies the stored
moments in the window as visible or hidden (by the first failed rule); `cut_short` says when the window held more
moments than one classification covers.
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime

from .db import iso
from .gate import MESSAGES, WITHHELD_NOTE, Gate, Resolution, cut_short
from .policy import PolicyLocked, scope_lines
from .retrieval import RetrievalError
from .scope import compile_scope


def lens(gate: Gate, agent_id: str, purpose: str, q: str | None = None, time_range: str | None = None,
         view_from: datetime | None = None, view_to: datetime | None = None, consent_id: str | None = None) -> dict:
    from .tools.memory import search

    try:
        policy = gate.policy()
    except PolicyLocked:  # what the agent would get now: the refusal every agent gets while the policy file is invalid
        if consent_id and gate.ledger.consent.get(consent_id, gate.clock()) is None:
            raise KeyError(consent_id) from None
        return {"decision": "deny", "reason": "policy_invalid", "message": MESSAGES["policy_invalid"]}
    if consent_id:
        c = gate.ledger.consent.get(consent_id, gate.clock())
        if c is None:
            raise KeyError(consent_id)
        agent_id, purpose = c["client_id"], c["purpose"]
        res = Resolution("would_ask" if c["status"] == "pending" else "allow", c["status"], gate.ledger.consent.grant_of(c),
                         f"consent:{c['id']}", c)
    else:
        agent = gate.clients.list().get(agent_id)
        known = agent is not None and agent.get("status") == "active"
        res = gate.resolve(agent_id if known else None, purpose, policy, dry_run=True, ignore_pause=True)
    if res.decision == "deny":
        return {"decision": "deny", "reason": res.reason, "message": MESSAGES.get(res.reason, "")}
    g = res.grant
    assert g is not None
    start, end = gate.window(g, time_range)
    out = {
        "decision": res.decision, "reason": res.reason, "grant_source": res.grant_source, "agent": agent_id, "purpose": purpose,
        "scope": {"lines": scope_lines(g), "from": iso(start), "to": iso(end), "fields": list(g.fields),
                  "max_items": g.max_items, "max_chars": g.max_chars, "masked": list(g.redact)},
        "items": [], "note": None, "counts": {"visible": 0, "hidden": 0, "hidden_by_reason": {}}, "moments": [],
    }
    if q and q.strip():
        try:
            r, rel = search(gate, g, policy, q, start, end, g.max_items)
            out["items"] = rel.items
            out["note"] = WITHHELD_NOTE if r.withheld else None
        except RetrievalError as e:
            out["error"] = e.reason
    if gate.index is not None:
        scope = compile_scope(g, start, end, policy.ingest.exclude)
        seen = gate.index.classify_window(scope, view_from or start, view_to or end)
        hidden = Counter(m["reason"] for m in seen.items if not m["visible"])
        out["moments"] = seen.items
        out["counts"] = {"visible": sum(m["visible"] for m in seen.items), "hidden": sum(hidden.values()), "hidden_by_reason": dict(hidden)}
        short = cut_short(seen)
        if short:
            out["cut_short"] = short
    return out
