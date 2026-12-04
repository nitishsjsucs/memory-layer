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
from dataclasses import dataclass, field, replace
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
from .workflows import release as wfrel
from .workflows.activity import activity_summary as _activity_summary, sessions as _sessions
from .workflows.catalog import CatalogError, WorkflowCatalog
from .workflows.evidence import EvidenceError, Resolver
from .workflows.workspace import TASKS, Change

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
EXAMPLE_CHARS, SUMMARY_CHARS = 220, 180
# Memory Layer's own workflow agents: one registered client per role, so every read and write names its role.
WORKFLOW_AGENTS = {f"workflow_{t}": t for t in TASKS}
WORKSPACE_ACTIONS = {"discover": {"context", "checkpoint", "handoff", "finish", "start", "propose"},
                     "deepen": {"context", "checkpoint", "handoff", "finish"},
                     "review": {"context", "checkpoint", "handoff", "finish", "reject", "publish"},
                     "maintain": {"context", "checkpoint", "handoff", "finish", "propose"}}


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


def _parse_bound(value: str | None) -> datetime | None:
    if not value or not isinstance(value, str):
        return None
    try:
        t = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return t if t.tzinfo else t.astimezone()


def narrow(g: Grant | None, app: str | None) -> Grant | None:
    """Restrict a grant to one app (or to audio). Never widens it: an app outside the grant matches nothing."""
    if g is None or not app or not app.strip():
        return g
    a = app.strip()
    if a.lower() in ("audio", "conversation", "meeting", "microphone"):
        return replace(g, sources=g.sources & {"audio"})
    allowed = g.allow_apps is None or a.lower() in {x.lower() for x in g.allow_apps}
    return replace(g, sources=g.sources - {"audio"}, allow_apps=frozenset({a}) if allowed else frozenset())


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


class _Budget:
    """Masks every string and charges it to the grant's character budget; drops what does not fit."""

    def __init__(self, g: Grant, out: Release):
        self.g, self.out, self.left = g, out, g.max_chars

    def put(self, text: str | None, limit: int | None = None) -> str | None:
        if not text:
            return None
        r = redact(text, self.g.redact)
        self.out.masked.update(r.counts)
        t = r.text
        if limit and len(t) > limit:
            t = t[: limit - 1].rstrip() + "…"
        if len(t) > self.left:
            self.out.truncated = True
            return None
        self.left -= len(t)
        self.out.used_chars = self.g.max_chars - self.left
        return t

    def evidence(self, m, text: str | None) -> None:
        """Record a released moment on the receipt (text None: a summary derived from it, no characters of its own)."""
        for r in self.out.released:
            if r["ref"] == m.ref:
                r["chars"] += len(text or "")
                return
        self.out.released.append({"ref": m.ref, "ts": iso(m.ts), "chars": len(text or "")})


def release_sessions(sessions: list[dict], g: Grant, cap: int) -> Release:
    """Minimise a day's work sessions: times, apps, the workflow it belongs to, and its first moment as evidence."""
    out = Release(truncated=len(sessions) > cap)
    b = _Budget(g, out)
    f = set(g.fields)
    for s in sessions[:cap]:
        item: dict = {"minutes": s["minutes"], "moments": s["moments"], "workflow": b.put(s.get("workflow"), 160) if s.get("workflow") else None,
                      "workflow_id": s.get("workflow_id")}
        if "time" in f:
            item["from"], item["to"] = s["start"], s["end"]
        if "app" in f:
            item["apps"] = s["apps"]
        m = s["first"]
        snap = {}
        if "window" in f:
            snap["window"] = b.put(m.window, 100)
        if "text" in f:
            snap["text"] = b.put(m.text, 160)
            if snap["text"]:
                b.evidence(m, snap["text"])
        if any(snap.values()):
            item["first"] = {k: v for k, v in snap.items() if v}
        out.items.append({k: v for k, v in item.items() if v is not None})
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
    catalog: WorkflowCatalog | None = None

    @property
    def receipts(self):
        return self.ledger.receipts

    # ------------------------------------------------------------------ helpers
    def _receipt(self, **body) -> dict:
        body.setdefault("ts", iso(self.clock()))
        return self.receipts.append(body)

    def window(self, g: Grant, time_range: str | None, start: str | None = None, end: str | None = None) -> tuple[datetime, datetime]:
        """The grant's look-back, narrowed by a named range and/or explicit ISO bounds. Never wider than the grant."""
        now = self.clock()
        lo = now - timedelta(hours=g.max_lookback_hours)
        hi = now
        if time_range == "today":
            local_midnight = now.astimezone().replace(hour=0, minute=0, second=0, microsecond=0)
            lo = max(lo, local_midnight.astimezone(timezone.utc))
        elif time_range in TIME_RANGES:
            lo = max(lo, now - timedelta(hours=TIME_RANGES[time_range]))
        for value, is_start in ((start, True), (end, False)):
            t = _parse_bound(value)
            if t is not None:
                lo, hi = (max(lo, t), hi) if is_start else (lo, min(hi, t))
        return lo, max(lo, hi)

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
    def search_memory(self, token: str | None, purpose: str, query: str, time_range: str | None = None, limit: int | None = None,
                      start: str | None = None, end: str | None = None, app: str | None = None) -> dict:
        return self._answer("search_memory", token, purpose, query, time_range, limit, start=start, end=end, app=app)

    def recent_activity(self, token: str | None, purpose: str, time_range: str | None = "last_hour", limit: int | None = None,
                        start: str | None = None, end: str | None = None, app: str | None = None) -> dict:
        """Moments inside the scope, oldest first. Without bounds: the most recent ones ("what was I just doing").
        With a start: read forward from it, in order (a session or an occurrence, in full)."""
        tr = None if (start or end) and not time_range else (time_range or "last_hour")
        return self._answer("recent_activity", token, purpose, "", tr, limit, chronological=True, start=start, end=end, app=app)

    def _answer(self, tool: str, token: str | None, purpose: str, query: str, time_range: str | None, limit: int | None,
                chronological: bool = False, start: str | None = None, end: str | None = None, app: str | None = None) -> dict:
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

        g = narrow(res.grant, app)
        assert g is not None
        bounds = (start, end)
        start, end = self.window(g, time_range, *bounds)
        cap = min(limit or g.max_items, g.max_items)
        try:
            if chronological and bounds[0] and self.index is not None:  # read forward from an explicit start
                scope = compile_scope(g, start, end, policy.ingest.exclude)
                from .retrieval import Retrieved
                r = Retrieved([Candidate(m, m.text, 0.0) for m in self.index.moments_in(scope, limit=cap + 1)], Counter(), "index_window")
            else:
                r = self.retriever.retrieve(g, query, start, end, policy.ingest.exclude, cap + 1)
        except RetrievalError as e:
            rec = self._receipt(**base, decision="error", reason=e.reason, grant=res.grant_source, detail=str(e), released=[], latency_ms=ms())
            return {"decision": "error", "reason": e.reason, "message": MESSAGES[e.reason], "items": [], "receipt_id": rec["seq"]}

        hits = r.hits
        if chronological and not (bounds[0] and self.index is not None):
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

    # ------------------------------------------------------------------ workflow tools (derived context, same gate)
    def _admit(self, tool: str, token: str | None, purpose: str, query: str) -> tuple[dict, Resolution, Policy, float]:
        client_id = self.clients.authenticate(token)
        policy = self.policy()
        base = {"tool": tool, "client_id": client_id or "unknown", "purpose": purpose, "policy_version": policy.version,
                "policy_sha256": policy.sha256[:12], "query_sha256": hashlib.sha256(query.encode("utf-8")).hexdigest()}
        res = self.resolve(client_id, purpose, policy)
        if res.decision == "allow" and res.consent and res.consent.get("uses_left") is not None:
            if not self.ledger.consent.consume(res.consent["id"]):
                res = self.resolve(client_id, purpose, policy)
        return base, res, policy, time.perf_counter()

    def _refuse(self, base: dict, res: Resolution, policy: Policy, t0: float) -> dict:
        extra = {"consent_id": res.consent["id"]} if res.consent else {}
        rec = self._receipt(**base, decision=res.decision, reason=res.reason, released=[],
                            latency_ms=round((time.perf_counter() - t0) * 1000, 2), **extra)
        out = {"decision": "consent_pending" if res.decision == "pending" else "deny", "reason": res.reason,
               "message": MESSAGES[res.reason], "policy_version": policy.version, "items": [], "receipt_id": rec["seq"]}
        if res.decision == "pending":
            out.update(consent_id=res.consent["id"], retry_after_s=RETRY_AFTER_S, request_expires_at=res.consent["request_expires_at"])
        return out

    def _scoped(self, g: Grant, policy: Policy, start: datetime, end: datetime):
        scope = compile_scope(g, start, end, policy.ingest.exclude)
        hidden = Counter(m["reason"] for m in self.index.classify(scope, start, end) if not m["visible"])
        return self.index.moments_in(scope), hidden

    def _allow(self, base: dict, res: Resolution, t0: float, start: datetime, end: datetime, rel: Release, g: Grant,
               derived: dict, hidden: Counter, cap: int) -> dict:
        rec = self._receipt(
            **base, decision="allow", reason=res.reason, grant=res.grant_source, retrieval="derived",
            scope={"from": iso(start), "to": iso(end)}, released=rel.released, masked=dict(rel.masked),
            derived_from=derived, withheld={"count": sum(hidden.values()), "by_reason": dict(hidden)},
            budget={"items": f"{len(rel.items)}/{cap}", "chars": f"{rel.used_chars}/{g.max_chars}"},
            latency_ms=round((time.perf_counter() - t0) * 1000, 2))
        out = {"decision": "allow", "reason": res.reason, "policy_version": self.policy().version, "items": rel.items,
               "truncated": rel.truncated, "receipt_id": rec["seq"]}
        if res.consent:
            left = res.consent["uses_left"]
            out["access"] = {"via": "consent", "expires_at": res.consent["expires_at"], "uses_left": None if left is None else left - 1}
        return out

    def _unavailable(self, base: dict) -> dict:
        rec = self._receipt(**base, decision="error", reason="memory_unavailable", released=[])
        return {"decision": "error", "reason": "memory_unavailable", "message": MESSAGES["memory_unavailable"], "items": [], "receipt_id": rec["seq"]}

    def _catalog_view(self, g: Grant, policy: Policy):
        start, end = self.window(g, None)
        wfs, held = wfrel.releasable(self.catalog.workflows())  # only what the owner reviewed; held: {id: reason}
        return wfs, wfrel.visible_refs(self.index, wfs, g, start, end, policy.ingest.exclude), start, end, held

    def find_workflows(self, token: str | None, purpose: str, q: str | None = None, limit: int | None = None) -> dict:
        """The user's recurring work, as Memory Layer's workflow agents mapped and verified it, shaped by this agent's scope."""
        base, res, policy, t0 = self._admit("find_workflows", token, purpose, f"find_workflows {q or ''}")
        if res.decision != "allow":
            return self._refuse(base, res, policy, t0)
        if self.index is None or self.catalog is None:
            return self._unavailable(base)
        g = res.grant
        wfs, visible, start, end, held = self._catalog_view(g, policy)
        out = Release()
        b = _Budget(g, out)
        cap = min(limit or g.max_items, g.max_items)
        items, withheld = [], 0
        for w in wfs:
            item = wfrel.release_workflow(w, g, visible, b.put, b.evidence, detail=False)
            if item is None:
                withheld += 1
                continue
            if q and (item.get("partial") or not wfrel.matches(w, q)):
                continue
            items.append(item)
        out.items = items[:cap]
        out.truncated = out.truncated or len(items) > cap
        hidden = Counter({"outside_scope": withheld}) if withheld else Counter()
        hidden.update(held.values())
        derived = {"catalog_revision": self.catalog.read()["revision"], "workflows": len(wfs), "released": len(out.items)}
        resp = self._allow(base, res, t0, start, end, out, g, derived, hidden, cap)
        if withheld or held:
            resp["note"] = WITHHELD_NOTE if withheld else wfrel.NOT_REVIEWED_NOTE
        return resp

    def get_workflow(self, token: str | None, purpose: str, workflow_id: str) -> dict:
        """One workflow in full: steps with their procedure and source quotes, timing, variations, open questions."""
        base, res, policy, t0 = self._admit("get_workflow", token, purpose, f"get_workflow {workflow_id}")
        if res.decision != "allow":
            return self._refuse(base, res, policy, t0)
        if self.index is None or self.catalog is None:
            return self._unavailable(base)
        g = res.grant
        wfs, visible, start, end, held = self._catalog_view(g, policy)
        w = next((w for w in wfs if w["id"] == workflow_id), None)
        out = Release()
        b = _Budget(g, out)
        item = wfrel.release_workflow(w, g, visible, b.put, b.evidence, detail=True) if w else None
        hidden = Counter()
        if item is None:  # the answer is the same either way: a held-back workflow is never confirmed to exist
            hidden["outside_scope" if w else held.get(workflow_id, "not_found")] = 1
        else:
            out.items = [item]
        derived = {"catalog_revision": self.catalog.read()["revision"], "workflow": workflow_id}
        resp = self._allow(base, res, t0, start, end, out, g, derived, hidden, 1)
        if item is None:
            resp["note"] = "No workflow with that id is inside your access. Call find_workflows for the ids you can read."
        return resp

    def reconstruct_day(self, token: str | None, purpose: str, day: str | None = "today", limit: int | None = None) -> dict:
        """One day inside the scope as work sessions in order, each named by the catalog workflow it belongs to."""
        base, res, policy, t0 = self._admit("reconstruct_day", token, purpose, f"reconstruct_day {day or ''}")
        if res.decision != "allow":
            return self._refuse(base, res, policy, t0)
        if self.index is None:
            return self._unavailable(base)
        g = res.grant
        local_now = self.clock().astimezone()
        if day in (None, "", "today"):
            d = local_now.date()
        elif day == "yesterday":
            d = local_now.date() - timedelta(days=1)
        else:
            try:
                d = datetime.strptime(day, "%Y-%m-%d").date()
            except ValueError:
                d = local_now.date()
        start, end = self.window(g, None)
        day_start = datetime.combine(d, datetime.min.time(), tzinfo=local_now.tzinfo).astimezone(timezone.utc)
        day_from, day_to = max(start, day_start), min(end, day_start + timedelta(days=1))
        hidden, sessions, wfs, held = Counter(), [], [], {}
        if day_from < day_to:
            scope = compile_scope(g, day_from, day_to, policy.ingest.exclude)
            hidden = Counter(m["reason"] for m in self.index.classify(scope, day_from, day_to) if not m["visible"])
            sessions = _sessions(self.index.moments_in(scope), limit=200)
            if self.catalog is not None:
                wfs, visible, _, _, held = self._catalog_view(g, policy)  # held: not used as labels until reviewed
                for s in sessions:
                    w = wfrel.label_session(wfs, s["start"], s["end"], visible)
                    s["workflow"], s["workflow_id"] = (w["title"], w["id"]) if w else (None, None)
        cap = min(limit or g.max_items, g.max_items)
        rel = release_sessions(sessions, g, cap)
        derived = {"sessions": len(sessions), "workflows": len(wfs), "day": d.isoformat(),
                   "workflows_not_reviewed": len(held)}  # here, not under withheld: withheld counts moments
        return self._allow(base, res, t0, day_from if day_from < day_to else start, day_to if day_from < day_to else end,
                           rel, g, derived, hidden, cap)

    # ------------------------------------------------------------------ Memory Layer's own workflow agents
    def activity_summary(self, token: str | None, purpose: str, start: str | None = None, end: str | None = None,
                         app: str | None = None, q: str | None = None, max_snippets: int | None = None,
                         max_snippet_chars: int | None = None) -> dict:
        """Where an interval's time went: apps and minutes, windows, work sessions, key texts, audio, snippets, stars."""
        base, res, policy, t0 = self._admit("activity_summary", token, purpose, f"activity_summary {start or ''} {end or ''} {q or ''}")
        if res.decision != "allow":
            return self._refuse(base, res, policy, t0)
        if self.index is None:
            return self._unavailable(base)
        g = narrow(res.grant, app)
        lo, hi = self.window(g, None if (start or end) else "last_7d", start, end)
        scope = compile_scope(g, lo, hi, policy.ingest.exclude)
        moments = self.index.moments_in(scope)
        hidden = Counter(m["reason"] for m in self.index.classify(scope, lo, hi) if not m["visible"])
        out = Release()
        b = _Budget(g, out)
        stars = self.catalog.stars() if self.catalog is not None else []
        summary = _activity_summary(moments, lo, hi, b.put, b.evidence, stars, max_snippets=max(1, min(max_snippets or 8, 12)),
                                    max_snippet_chars=max(160, min(max_snippet_chars or 500, 1200)), q=q)
        out.items = [summary]
        resp = self._allow(base, res, t0, lo, hi, out, g, {"moments": len(moments)}, hidden, 1)
        resp["summary"] = resp.pop("items")[0]
        return resp

    def workflow_workspace(self, token: str | None, action: str, *, expected_revision: int | None = None,
                           catalog_revision: int | None = None, draft_id: str | None = None, workflow_id: str | None = None,
                           assignee: str | None = None, payload: dict | None = None, note: str | None = None) -> dict:
        """The workflow agents' shared drafts and the catalog they publish to. Only Memory Layer's own workflow agents."""
        client_id = self.clients.authenticate(token)
        task = WORKFLOW_AGENTS.get(client_id or "")
        policy = self.policy()
        base = {"tool": "workflow_workspace", "client_id": client_id or "unknown", "purpose": "workflow_mapping", "action": action,
                "policy_version": policy.version, "policy_sha256": policy.sha256[:12], "query_sha256": hashlib.sha256(action.encode()).hexdigest()}
        if draft_id:
            base["draft_id"] = draft_id
        if workflow_id:
            base["workflow_id"] = workflow_id

        def refuse(reason: str, message: str) -> dict:
            rec = self._receipt(**base, decision="deny", reason=reason, released=[])
            return {"ok": False, "error": message, "receipt_id": rec["seq"]}

        if client_id is None:
            return refuse("unknown_client", MESSAGES["unknown_client"])
        if task is None:
            return refuse("not_a_workflow_agent", "Only Memory Layer's own workflow agents use the workflow workspace.")
        res = self.resolve(client_id, "workflow_mapping", policy)
        if res.decision != "allow":
            return refuse(res.reason, MESSAGES.get(res.reason, res.reason))
        if self.catalog is None or self.index is None:
            return refuse("memory_unavailable", MESSAGES["memory_unavailable"])
        if action not in WORKSPACE_ACTIONS[task]:
            return refuse("action_not_allowed", f"{task} cannot {action}. Your actions: {sorted(WORKSPACE_ACTIONS[task])}.")
        cat = self.catalog
        try:
            if action == "context":
                lo, hi = self.window(res.grant, None)
                result = cat.context(task, draft_id, workflow_id, Resolver(self.index, res.grant, lo, hi, policy.ingest.exclude))
            elif action == "start":
                result = cat.start(task)
            elif action == "publish":
                if expected_revision is None or catalog_revision is None or not draft_id:
                    raise CatalogError("publish needs draft_id, expected_revision and catalog_revision from the latest context.")
                g = res.grant
                lo, hi = self.window(g, None)
                result = cat.publish(draft_id, expected_revision, catalog_revision, note or "", Resolver(self.index, g, lo, hi, policy.ingest.exclude),
                                     payload)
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
            rec = self._receipt(**base, decision="error", reason="workspace_refused", detail=str(e)[:600], released=[])
            return {"ok": False, "error": f"Workflow operation failed: {e}", "receipt_id": rec["seq"]}
        extra = {}
        if action == "publish":
            extra["derived_from"] = {"verified_references": result.get("verifiedReferences"), "workflow_id": result.get("workflowId")}
        rec = self._receipt(**base, decision="allow", reason="granted", grant=res.grant_source, released=[], **extra)
        if action != "context":
            result = {**result, "remaining": cat.remaining(task)}
        return {"ok": True, **result, "observedAt": iso(self.clock()), "receipt_id": rec["seq"]}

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
