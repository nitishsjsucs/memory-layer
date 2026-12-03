"""The privacy gate: authenticate -> decide (grant, consent, pause) -> scoped retrieval -> minimise -> receipt -> answer.

Rules borrowed from Lifestream's door (Apache-2.0): decide before anything is released, one fixed line when
matches were withheld (never how many or where), and a receipt written before the answer leaves.
Our additions: purpose as the policy key, minimisation (fields, item and character budgets, a second
redaction), purpose-bound consent with an expiry, and scope compiled into the retrieval query (Phase 1).

Order of checks for a request:
1. unknown or revoked agent       -> deny  unknown_client
2. memory paused by the user      -> deny  paused
3. purpose not in the catalogue   -> deny  purpose_unknown
4. standing grant in policy.yaml  -> allow (grant = policy)
5. approved, unexpired consent    -> allow (grant = consent:<id>, the scope the user approved)
6. denied within the last hour    -> deny  consent_denied
7. purpose is requestable         -> consent_pending (the user decides in the console; the agent retries)
8. otherwise                      -> deny  purpose_not_granted
"""

from __future__ import annotations

import hashlib
import time
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Callable

from .clients import ClientRegistry
from .consent import RETRY_AFTER_S
from .db import iso
from .index import MemoryIndex
from .ledger import Ledger
from .policy import Grant, Policy, describe_access, scope_lines
from .redact import redact
from .retrieval import Candidate, RetrievalError
from .scope import compile_scope

WITHHELD_NOTE = "More moments matched, but they are outside your access for this purpose."
MESSAGES = {
    "unknown_client": "This agent is not connected to Memory Layer. Ask the user to connect it.",
    "paused": "The user has paused Memory Layer. Nothing was searched.",
    "purpose_unknown": "That purpose is not in the purpose catalogue. Call my_access to see what you may ask for.",
    "purpose_not_granted": "This agent has no access for that purpose, and it cannot be requested. Call my_access to see what is allowed.",
    "consent_denied": "The user declined this request recently. Do not ask again for this purpose now.",
    "consent_pending": f"Memory Layer asked the user to approve this purpose for you. Nothing was searched. Tell the user, then try again in about {RETRY_AFTER_S} seconds.",
    "capture_unavailable": "Memory is temporarily unavailable. Nothing was released.",
    "memory_unavailable": "Memory is temporarily unavailable. Nothing was released.",
}
TIME_RANGES = {"last_hour": 1, "last_24h": 24, "last_7d": 168}


@dataclass
class Resolution:
    decision: str  # allow | deny | pending | would_ask
    reason: str
    grant: Grant | None = None
    grant_source: str | None = None  # policy | consent:<id> | consent_template
    consent: dict | None = None


@dataclass
class Release:
    items: list = field(default_factory=list)
    released: list = field(default_factory=list)
    masked: Counter = field(default_factory=Counter)
    used_chars: int = 0
    truncated: bool = False


def release(cands: list[Candidate], g: Grant, cap: int) -> Release:
    """Minimise: at most `cap` items and `g.max_chars` characters, only the granted fields, masked per grant."""
    out = Release(truncated=len(cands) > cap)
    budget = g.max_chars
    for c in cands[:cap]:
        if budget <= 0:
            out.truncated = True
            break
        r = redact(c.text, g.redact)
        out.masked.update(r.counts)
        text = r.text
        if len(text) > budget:
            text, out.truncated = text[: max(0, budget - 1)].rstrip() + "…", True
        budget -= len(text)
        m = c.moment
        item = {"text": text}
        if "time" in g.fields:
            item["time"] = iso(m.ts)
        if "source" in g.fields:
            item["source"] = m.source
        if "app" in g.fields and m.app:
            item["app"] = m.app
        if "window" in g.fields and m.window:
            item["window"] = m.window
        if "url" in g.fields and m.url:
            item["url"] = m.url
        if "speaker" in g.fields and m.speaker:
            item["speaker"] = m.speaker
        out.items.append(item)
        out.released.append({"ref": m.ref, "ts": iso(m.ts), "chars": len(text)})
    out.used_chars = g.max_chars - budget
    return out


@dataclass
class Gate:
    policy: Callable[[], Policy]
    clients: ClientRegistry
    retriever: object  # IndexRetriever | CapturePostFilter
    ledger: Ledger
    clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc)
    index: MemoryIndex | None = None  # for the lens overlay; None in post-filter mode
    on_consent_request: Callable[[dict], None] | None = None

    @property
    def receipts(self):
        return self.ledger.receipts

    # ------------------------------------------------------------------ helpers
    def _receipt(self, **body) -> dict:
        body.setdefault("ts", iso(self.clock()))
        return self.receipts.append(body)

    def window(self, g: Grant, time_range: str | None) -> tuple[datetime, datetime]:
        now = self.clock()
        start = now - timedelta(hours=g.max_lookback_hours)
        if time_range == "today":
            local_midnight = now.astimezone().replace(hour=0, minute=0, second=0, microsecond=0)
            start = max(start, local_midnight.astimezone(timezone.utc))
        elif time_range in TIME_RANGES:
            start = max(start, now - timedelta(hours=TIME_RANGES[time_range]))
        return start, now

    def resolve(self, client_id: str | None, purpose: str, policy: Policy, *, dry_run: bool = False, ignore_pause: bool = False,
                reason: str | None = None) -> Resolution:
        now = self.clock()
        if client_id is None:
            return Resolution("deny", "unknown_client")
        if not ignore_pause and self.ledger.pause.is_paused(now):
            return Resolution("deny", "paused")
        if purpose not in policy.purposes:
            return Resolution("deny", "purpose_unknown")
        d = policy.decide(client_id, purpose)
        if d.allow:
            return Resolution("allow", "granted", d.grant, "policy")
        c = self.ledger.consent.active(client_id, purpose, now)
        if c is not None:
            return Resolution("allow", "consented", self.ledger.consent.grant_of(c), f"consent:{c['id']}", c)
        if self.ledger.consent.recently_denied(client_id, purpose, now):
            return Resolution("deny", "consent_denied")
        if policy.requestable(purpose):
            if dry_run:
                return Resolution("would_ask", "consent_required", policy.consent_grants[purpose], "consent_template")
            c, created = self.ledger.consent.request(client_id, purpose, policy.consent_grants[purpose], now, reason)
            if created and self.on_consent_request:
                try:
                    self.on_consent_request(c)
                except Exception:  # a notification failure must never change the decision
                    pass
            return Resolution("pending", "consent_pending", consent=c)
        return Resolution("deny", "purpose_not_granted")

    # ------------------------------------------------------------------ MCP tools
    def search_memory(self, token: str | None, purpose: str, query: str, time_range: str | None = None, limit: int | None = None) -> dict:
        return self._answer("search_memory", token, purpose, query, time_range, limit)

    def recent_activity(self, token: str | None, purpose: str, time_range: str | None = "last_hour", limit: int | None = None) -> dict:
        """The most recent moments inside the scope, oldest first: "what was I just doing / what was just said"."""
        return self._answer("recent_activity", token, purpose, "", time_range or "last_hour", limit, chronological=True)

    def _answer(self, tool: str, token: str | None, purpose: str, query: str, time_range: str | None, limit: int | None,
                chronological: bool = False) -> dict:
        t0 = time.perf_counter()
        client_id = self.clients.authenticate(token)
        policy = self.policy()
        base = {
            "tool": tool,
            "client_id": client_id or "unknown",
            "purpose": purpose,
            "policy_version": policy.version,
            "policy_sha256": policy.sha256[:12],
            "query_sha256": hashlib.sha256(query.encode("utf-8")).hexdigest(),
        }
        res = self.resolve(client_id, purpose, policy)
        if res.decision == "allow" and res.consent and res.consent.get("uses_left") is not None:
            if not self.ledger.consent.consume(res.consent["id"]):  # a one-time approval was already used
                res = self.resolve(client_id, purpose, policy)

        def ms() -> float:
            return round((time.perf_counter() - t0) * 1000, 2)

        if res.decision != "allow":
            extra = {"consent_id": res.consent["id"]} if res.consent else {}
            rec = self._receipt(**base, decision=res.decision, reason=res.reason, released=[], latency_ms=ms(), **extra)
            out = {"decision": "consent_pending" if res.decision == "pending" else "deny", "reason": res.reason,
                   "message": MESSAGES[res.reason], "policy_version": policy.version, "items": [], "receipt_id": rec["seq"]}
            if res.decision == "pending":
                out.update(consent_id=res.consent["id"], retry_after_s=RETRY_AFTER_S, request_expires_at=res.consent["request_expires_at"])
            return out

        g = res.grant
        assert g is not None
        start, end = self.window(g, time_range)
        cap = min(limit or g.max_items, g.max_items)
        try:
            r = self.retriever.retrieve(g, query, start, end, policy.ingest.exclude, cap + 1)
        except RetrievalError as e:
            rec = self._receipt(**base, decision="error", reason=e.reason, grant=res.grant_source, detail=str(e), released=[], latency_ms=ms())
            return {"decision": "error", "reason": e.reason, "message": MESSAGES[e.reason], "items": [], "receipt_id": rec["seq"]}

        hits = r.hits
        if chronological:
            hits = sorted(hits[:cap], key=lambda c: c.moment.ts) + hits[cap:]
        rel = release(hits, g, cap)
        rec = self._receipt(
            **base,
            decision="allow",
            reason=res.reason,
            grant=res.grant_source,
            retrieval=r.mode,
            scope={"from": iso(start), "to": iso(end)},
            released=rel.released,
            masked=dict(rel.masked),
            withheld={"count": sum(r.withheld.values()), "by_reason": dict(r.withheld)},
            budget={"items": f"{len(rel.items)}/{g.max_items}", "chars": f"{rel.used_chars}/{g.max_chars}"},
            latency_ms=ms(),
        )
        out = {"decision": "allow", "reason": res.reason, "policy_version": policy.version, "items": rel.items,
               "truncated": rel.truncated, "receipt_id": rec["seq"]}
        if res.consent:
            left = res.consent["uses_left"]
            out["access"] = {"via": "consent", "expires_at": res.consent["expires_at"], "uses_left": None if left is None else left - 1}
        if r.withheld:
            out["note"] = WITHHELD_NOTE
        return out

    def request_access(self, token: str | None, purpose: str, reason: str | None = None) -> dict:
        """Ask the user for a purpose up front, without searching. The reason is shown to the user as the agent's words."""
        client_id = self.clients.authenticate(token)
        policy = self.policy()
        res = self.resolve(client_id, purpose, policy, reason=reason)
        extra = {"consent_id": res.consent["id"]} if res.consent else {}
        rec = self._receipt(tool="request_access", client_id=client_id or "unknown", purpose=purpose, decision=res.decision,
                            reason=res.reason, grant=res.grant_source, policy_version=policy.version, released=[], **extra)
        if res.decision == "allow":
            g = res.grant
            return {"decision": "allow", "reason": res.reason, "message": "You already have access for this purpose; call search_memory.",
                    "access": describe_access(g, policy.purposes.get(purpose, "")), "receipt_id": rec["seq"]}
        out = {"decision": "consent_pending" if res.decision == "pending" else "deny", "reason": res.reason,
               "message": MESSAGES[res.reason], "receipt_id": rec["seq"]}
        if res.decision == "pending":
            out.update(consent_id=res.consent["id"], retry_after_s=RETRY_AFTER_S, request_expires_at=res.consent["request_expires_at"])
        return out

    def my_access(self, token: str | None) -> dict:
        client_id = self.clients.authenticate(token)
        policy = self.policy()
        now = self.clock()
        self._receipt(tool="my_access", client_id=client_id or "unknown", decision="allow" if client_id else "deny",
                      reason="granted" if client_id else "unknown_client", policy_version=policy.version, released=[])
        if client_id is None:
            return {"decision": "deny", "reason": "unknown_client", "message": MESSAGES["unknown_client"]}
        access = [{**a, "via": "policy"} for a in policy.access_for(client_id)]
        for c in self.ledger.consent.active_for(client_id, now):
            g = self.ledger.consent.grant_of(c)
            access.append({**describe_access(g, policy.purposes.get(c["purpose"], "")), "via": "consent",
                           "expires_at": c["expires_at"], "uses_left": c["uses_left"]})
        held = {a["purpose"] for a in access}
        can_request = [{"purpose": p, "description": policy.purposes.get(p, "")} for p in sorted(policy.consent_grants) if p not in held]
        return {"agent": client_id, "policy_version": policy.version, "paused": self.ledger.pause.is_paused(now),
                "access": access, "can_request": can_request, "default": "deny"}

    # ------------------------------------------------------------------ the owner's lens (dry run, no receipt)
    def lens(self, agent_id: str, purpose: str, q: str | None = None, time_range: str | None = None,
             view_from: datetime | None = None, view_to: datetime | None = None, consent_id: str | None = None) -> dict:
        policy = self.policy()
        if consent_id:
            c = self.ledger.consent.get(consent_id, self.clock())
            if c is None:
                raise KeyError(consent_id)
            agent_id, purpose = c["client_id"], c["purpose"]
            res = Resolution("would_ask" if c["status"] == "pending" else "allow", c["status"], self.ledger.consent.grant_of(c), f"consent:{c['id']}", c)
        else:
            agent = self.clients.list().get(agent_id)
            known = agent is not None and agent.get("status") == "active"
            res = self.resolve(agent_id if known else None, purpose, policy, dry_run=True, ignore_pause=True)
        if res.decision == "deny":
            return {"decision": "deny", "reason": res.reason, "message": MESSAGES.get(res.reason, "")}
        g = res.grant
        assert g is not None
        start, end = self.window(g, time_range)
        out = {
            "decision": res.decision, "reason": res.reason, "grant_source": res.grant_source, "agent": agent_id, "purpose": purpose,
            "scope": {"lines": scope_lines(g), "from": iso(start), "to": iso(end), "fields": list(g.fields),
                      "max_items": g.max_items, "max_chars": g.max_chars, "masked": list(g.redact)},
            "items": [], "note": None, "counts": {"visible": 0, "hidden": 0, "hidden_by_reason": {}}, "moments": [],
        }
        if q and q.strip():
            try:
                r = self.retriever.retrieve(g, q, start, end, policy.ingest.exclude, g.max_items + 1)
                out["items"] = release(r.hits, g, g.max_items).items
                out["note"] = WITHHELD_NOTE if r.withheld else None
            except RetrievalError as e:
                out["error"] = e.reason
        if self.index is not None:
            scope = compile_scope(g, start, end, policy.ingest.exclude)
            moments = self.index.classify(scope, view_from or start, view_to or end)
            hidden = Counter(m["reason"] for m in moments if not m["visible"])
            out["moments"] = moments
            out["counts"] = {"visible": sum(m["visible"] for m in moments), "hidden": sum(hidden.values()), "hidden_by_reason": dict(hidden)}
        return out
