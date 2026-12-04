"""The privacy gate: authenticate -> decide (grant, consent, pause) -> scoped retrieval -> minimise -> receipt -> answer.

Rules borrowed from Lifestream's door (Apache-2.0): decide before anything is released, one fixed line when
matches were withheld (never how many or where), and a receipt written before the answer leaves.
Our additions: purpose as the policy key, minimisation (fields, item and character budgets, a second
redaction), purpose-bound consent with an expiry, and scope compiled into the retrieval query (Phase 1).

Order of checks for a request:
1. unknown or revoked agent       -> deny  unknown_client
2. the policy file is invalid     -> deny  policy_invalid (memoryd is locked: no tool runs, every agent is refused)
3. a tool for named clients only  -> deny  (the tool's own reason, e.g. not_a_workflow_agent)
4. memory paused by the user      -> deny  paused
5. purpose not in the catalogue   -> deny  purpose_unknown
6. standing grant in policy.yaml  -> allow (grant = policy)
7. approved, unexpired consent    -> allow (grant = consent:<id>, the scope the user approved)
8. denied within the last hour    -> deny  consent_denied
9. purpose is requestable         -> consent_pending (the user decides in the console; the agent retries)
10. otherwise                     -> deny  purpose_not_granted

Every MCP tool runs through one admission path, `Call`: who called, the policy read once, the resolution, the receipt
base, and the refuse, fail and allow endings, so each call leaves exactly one receipt. The tools themselves are
declared in `memoryd/tools/`. Whatever they release goes through `Release.entry`, the only way a stored string leaves.
"""

from __future__ import annotations

import hashlib
import time
from collections import Counter
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from typing import Callable

from .capture import Moment
from .clients import ClientRegistry
from .consent import RETRY_AFTER_S
from .db import iso
from .index import MemoryIndex, Window
from .ingest import clean_url
from .ledger import Ledger
from .policy import Grant, Policy, PolicyLocked
from .redact import redact
from .retrieval import Candidate
from .workflows.catalog import WorkflowCatalog

WITHHELD_NOTE = "More moments matched, but they are outside your access for this purpose."
CUT_SHORT_NOTE = "The time window held more moments than one read covers; moments before cutoff were not read. Narrow the window."
MESSAGES = {
    "unknown_client": "This agent is not connected to Memory Layer. Ask the user to connect it.",
    "paused": "The user has paused Memory Layer. Nothing was searched.",
    "purpose_unknown": "That purpose is not in the purpose catalogue. Call my_access to see what you may ask for.",
    "purpose_not_granted": "This agent has no access for that purpose, and it cannot be requested. Call my_access to see what is allowed.",
    "consent_denied": "The user declined this request recently. Do not ask again for this purpose now.",
    "consent_pending": f"Memory Layer asked the user to approve this purpose for you. Nothing was searched. Tell the user, then try again in about {RETRY_AFTER_S} seconds.",
    "policy_invalid": "The owner's Memory Layer policy file has an error, so nothing is shared with any agent until the owner "
                      "fixes it. Nothing was searched. Tell the user; do not retry until they have.",
    "capture_unavailable": "Memory is temporarily unavailable. Nothing was released.",
    "memory_unavailable": "Memory is temporarily unavailable. Nothing was released.",
}
TIME_RANGES = {"last_hour": 1, "last_24h": 24, "last_7d": 168}
MOMENT_FIELDS = ("app", "window", "url", "speaker")  # a moment's strings besides its text, each released only if granted


@dataclass
class Resolution:
    decision: str  # allow | deny | pending | would_ask
    reason: str
    grant: Grant | None = None
    grant_source: str | None = None  # policy | consent:<id> | consent_template
    consent: dict | None = None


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


def cut_short(w: Window | None) -> dict | None:
    """How a bounded read was cut, for the answer and the receipt (None when it read the whole window)."""
    if w is None or not w.truncated:
        return None
    return {"kept": w.kept, "cutoff": iso(w.cutoff) if w.cutoff else None}


# ---------------------------------------------------------------------------------------------- what leaves the gate
def release_url(url: str, types, counts: Counter, *, stored: bool = True) -> str:
    """A URL as it may leave: no credentials, fragment or query values, the path masked (ingest's `clean_url`).
    A stored URL keeps the query parameter names ingest kept (`?order&refund`); a URL straight from the capture
    service (post-filter mode) is cleaned from scratch, so a bare query part, which may be a token, is dropped."""
    if stored:
        base, _, query = url.split("#", 1)[0].partition("?")
        names = [p.split("=", 1)[0] for p in query.split("&") if p]
        url = base + ("?" + "&".join(f"{n}=" for n in names) if names else "")
    return clean_url(url, types, counts) or ""


class Release:
    """Everything one call releases, and the only way a stored string leaves the gate.

    `entry` is that way: one entry of an answer (a moment, a session, a workflow step), whole or not at all. Each part
    is masked with the grant's redaction (URLs also lose credentials, query values and fragment, whatever ingest
    already did: `release_url`) and shortened to its limit; a part whose moment field the grant does not release is
    absent, never null. The entry is charged to the character budget as one: if it does not fit, none of it is
    released or charged and the answer is marked truncated. So a budget yields fewer entries, never hollow ones. Masks
    are counted for what is released. `cite` records which moment released characters came from, so the receipt
    lists references and sizes, never the text. A Release without a budget (the workflow workspace) still masks,
    counts and records.
    """

    def __init__(self, g: Grant, *, budget: bool = True, stored: bool = True):
        self.g, self.stored = g, stored  # stored: moments come from memoryd's index (not straight from capture)
        self.fields = set(g.fields)
        self.left: int | None = g.max_chars if budget else None
        self.items: list = []
        self.released: list[dict] = []
        self._refs: dict[str, dict] = {}
        self.masked: Counter = Counter()
        self.chars = 0
        self.truncated = False

    @property
    def used_chars(self) -> int:
        return self.chars

    def _mask(self, value: str, field: str | None, limit: int | None, counts: Counter) -> str:
        if field == "url":
            text = release_url(value, self.g.redact, counts, stored=self.stored)
        else:
            r = redact(value, self.g.redact)
            text = r.text
            counts.update(r.counts)
        if limit and len(text) > limit:
            text = text[: limit - 1].rstrip() + "…"
        return text

    def entry(self, parts: dict, *, cut: str | None = None) -> dict | None:
        """One entry, whole or None (it did not fit what is left of the budget; the release is then truncated).

        `parts` maps each key to (value, limit, field): a string or a list of strings, the longest each may be, and the
        moment field it is (text, app, window, url, speaker), which the grant must release; field None is text the
        caller already decided to release (a workflow title an agent wrote). A part the grant does not release, or an
        empty string, is left out; a granted list stays, even empty. `cut` names one string part (a snippet's text)
        that may be shortened to fit instead, keeping at least one character."""
        out: dict = {}
        counts: Counter = Counter()
        for key, (value, limit, field) in parts.items():
            if field is not None and field not in self.fields:
                continue
            if isinstance(value, (list, tuple)):
                out[key] = [self._mask(v, field, limit, counts) for v in value if v and isinstance(v, str)]
            elif value and isinstance(value, str):
                out[key] = self._mask(value, field, limit, counts)
        size = _size(out)
        if self.left is not None and size > self.left:
            self.truncated = True
            room = self.left - (size - len(out.get(cut) or ""))
            if not isinstance(out.get(cut), str) or room < 1:
                return None
            out[cut] = out[cut][: room - 1].rstrip() + "…" if room > 1 else out[cut][:1]
            size = _size(out)
        if self.left is not None:
            self.left -= size
        self.chars += size
        self.masked.update(counts)
        return out

    def put(self, value: str | None, limit: int | None = None, field: str | None = None, *, cut: bool = False) -> str | None:
        """One string as an entry of its own: masked and charged whole, or None (not granted, empty, or no room)."""
        out = self.entry({"v": (value, limit, field)}, cut="v" if cut else None)
        return out.get("v") if out else None

    def cite(self, m: Moment, text: str | None = None, chars: int = 0) -> None:
        """Record that `text` (or `chars` characters) came from moment `m`; neither: something derived from it."""
        r = self._refs.get(m.ref)
        if r is None:
            r = self._refs[m.ref] = {"ref": m.ref, "ts": iso(m.ts), "chars": 0}
            self.released.append(r)
        r["chars"] += len(text or "") + chars

    def moment(self, m: Moment, text: str, limit: int | None = None) -> dict | None:
        """One moment as the grant releases it: its text (cut to fit) and every other granted field, or None."""
        out = self.entry({"text": (text, limit, "text"), **{f: (getattr(m, f), None, f) for f in MOMENT_FIELDS}}, cut="text")
        if not out or not out.get("text"):
            return None
        item: dict = {"text": out.pop("text")}
        if "time" in self.fields:
            item["time"] = iso(m.ts)
        if "source" in self.fields:
            item["source"] = m.source
        item.update(out)
        self.cite(m, chars=_size(item) - len(item.get("time", "")) - len(item.get("source", "")))
        return item

    def moments(self, cands: list[Candidate], cap: int) -> "Release":
        """Search results: at most `cap` moments within the budget."""
        self.truncated = self.truncated or len(cands) > cap
        for c in cands[:cap]:
            item = self.moment(c.moment, c.text)
            if item is None:
                break
            self.items.append(item)
        return self

    def budget(self, items_max: int) -> dict:
        out = {"items": f"{len(self.items)}/{items_max}", "chars": f"{self.chars}/{self.g.max_chars}"}
        if self.truncated:
            out["truncated"] = True
        return out


def _size(entry: dict) -> int:
    """Characters in an entry's strings (lists included)."""
    return sum(len(v) if isinstance(v, str) else sum(len(x) for x in v) if isinstance(v, list) else 0 for v in entry.values())


def release(cands: list[Candidate], g: Grant, cap: int) -> Release:
    """Minimise search results: at most `cap` items and `g.max_chars` characters, only the granted fields, masked."""
    return Release(g).moments(cands, cap)


# ---------------------------------------------------------------------------------------------- one call, admission to receipt
class Call:
    """One agent call from admission to its one receipt.

    Built by the tool dispatcher for a declared tool: it authenticates the caller and reads the policy once, and every
    decision, answer and receipt of the call uses that snapshot. `admit` resolves the caller's access; the endings
    (`refuse`, `fail`, `allow`, or `receipt` for a tool that shapes its own answer) write the receipt, built from the one
    base made here. A second receipt for one call is a bug and raises.
    """

    def __init__(self, gate: "Gate", tool, token: str | None):
        self.gate, self.tool, self.token = gate, tool, token
        self.t0 = time.perf_counter()
        self.client_id = gate.clients.authenticate(token)
        # While the policy file is invalid there is no policy to decide with: the call is refused (policy_invalid) and its
        # receipt names the last valid policy, or null when memoryd started locked and never had one.
        self.locked: PolicyLocked | None = None
        try:
            self.policy: Policy = gate.policy()
            named = self.policy
        except PolicyLocked as e:
            self.policy, self.locked, named = None, e, e.last_valid
        self.base: dict = {"tool": tool.name, "client_id": self.client_id or "unknown",
                           "policy_version": named.version if named else None,
                           "policy_sha256": named.sha256[:12] if named else None}
        self.res: Resolution | None = None
        self.record: dict | None = None

    # ---------------------------------------------------------------- admission
    def describe(self, **fields) -> None:
        """Add the call's own identifiers to the receipt base (a workspace action, the draft it names)."""
        self.base.update({k: v for k, v in fields.items() if v is not None})

    def admit(self, purpose: str | None = None, *, query: str | None = None, reason: str | None = None,
              consume: bool = True) -> Resolution:
        """Decide this call. Without a purpose only the caller is checked (my_access). `query` is hashed into the
        receipt, never stored. `consume` uses up one search of a once-approval."""
        if purpose is not None:
            self.base["purpose"] = purpose
        if query is not None:
            self.base["query_sha256"] = hashlib.sha256(query.encode("utf-8")).hexdigest()
        gate = self.gate
        if self.client_id is None:
            res = Resolution("deny", "unknown_client")
        elif self.locked is not None:
            res = Resolution("deny", "policy_invalid")
        elif not self.tool.callable_by(self.client_id):
            res = Resolution("deny", self.tool.refusal[0])
        elif purpose is None:
            res = Resolution("allow", "granted")
        else:
            res = gate.resolve(self.client_id, purpose, self.policy, reason=reason)
            if consume and res.decision == "allow" and res.consent and res.consent.get("uses_left") is not None:
                if not gate.ledger.consent.consume(res.consent["id"]):  # a one-time approval was already used
                    res = gate.resolve(self.client_id, purpose, self.policy, reason=reason)
        self.res = res
        return res

    @property
    def allowed(self) -> bool:
        return self.res is not None and self.res.decision == "allow"

    @property
    def grant(self) -> Grant | None:
        return self.res.grant if self.res else None

    def message(self, reason: str) -> str:
        return self.tool.refusal[1] if reason == self.tool.refusal[0] else MESSAGES.get(reason, reason)

    # ---------------------------------------------------------------- endings
    def receipt(self, decision: str, reason: str, **fields) -> dict:
        """Write this call's receipt: the base, the decision, what was released (refs and sizes) and the latency."""
        if self.record is not None:
            raise RuntimeError(f"{self.tool.name} wrote a second receipt for one call")
        body = {**self.base, "decision": decision, "reason": reason, "released": [], **fields,
                "latency_ms": round((time.perf_counter() - self.t0) * 1000, 2), "ts": iso(self.gate.clock())}
        self.record = self.gate.receipts.append(body)
        return self.record

    def refuse(self, reason: str | None = None, message: str | None = None) -> dict:
        """No access (the resolution's reason), or a refusal the tool decided (`reason`, decision deny)."""
        res = self.res or Resolution("deny", reason or "unknown_client")
        why = reason or res.reason
        text = message or self.message(why)
        if self.tool.style == "ok":
            rec = self.receipt("deny", why)
            return {"ok": False, "error": text, "receipt_id": rec["seq"]}
        pending = reason is None and res.decision == "pending"
        rec = self.receipt("pending" if pending else "deny", why, **({"consent_id": res.consent["id"]} if pending else {}))
        out = {"decision": "consent_pending" if pending else "deny", "reason": why, "message": text,
               "policy_version": self.base["policy_version"], "items": [], "receipt_id": rec["seq"]}
        if pending:
            out.update(consent_id=res.consent["id"], retry_after_s=RETRY_AFTER_S, request_expires_at=res.consent["request_expires_at"])
        return out

    def fail(self, reason: str, detail: str | None = None, message: str | None = None) -> dict:
        """Admitted, but the work could not be done (memory unavailable, a refused workspace write). Nothing released."""
        extra = {"grant": self.res.grant_source} if self.res and self.res.grant_source else {}
        if detail:
            extra["detail"] = detail
        rec = self.receipt("error", reason, **extra)
        text = message or MESSAGES.get(reason, reason)
        if self.tool.style == "ok":
            return {"ok": False, "error": text, "receipt_id": rec["seq"]}
        return {"decision": "error", "reason": reason, "message": text, "items": [], "receipt_id": rec["seq"]}

    def allow(self, rel: Release, *, scope: tuple[datetime, datetime], retrieval: str, items_max: int,
              withheld: Counter | None = None, at_least: bool = False, derived: dict | None = None,
              read: Window | None = None, **answer) -> dict:
        """The answer and receipt for a release: items, refs and sizes, masks, budget, what was withheld (counts for
        the owner only; the agent gets a fixed note) and whether a read was cut short."""
        res = self.res
        held = withheld or Counter()
        wh = {"count": sum(held.values()), "by_reason": dict(held)}
        if at_least:
            wh["at_least"] = True
        fields = {"grant": res.grant_source, "retrieval": retrieval, "scope": {"from": iso(scope[0]), "to": iso(scope[1])},
                  "released": rel.released, "masked": dict(rel.masked), "withheld": wh, "budget": rel.budget(items_max)}
        if derived is not None:
            fields["derived_from"] = derived
        short = cut_short(read)
        if short:
            fields["cut_short"] = short
        rec = self.receipt("allow", res.reason, **fields)
        out = {"decision": "allow", "reason": res.reason, "policy_version": self.policy.version, "items": rel.items,
               "truncated": rel.truncated, "receipt_id": rec["seq"]}
        if res.consent:
            left = res.consent["uses_left"]
            out["access"] = {"via": "consent", "expires_at": res.consent["expires_at"], "uses_left": None if left is None else left - 1}
        if short:
            out["cut_short"] = {**short, "note": CUT_SHORT_NOTE}
        out.update({k: v for k, v in answer.items() if v is not None})
        return out


# ---------------------------------------------------------------------------------------------- the gate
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

    # ------------------------------------------------------------------ MCP tools (declared in memoryd/tools/)
    def call_tool(self, name: str, token: str | None, args: dict | None = None) -> dict:
        """Run a registered tool for the agent holding `token`, exactly as the MCP server does."""
        from .tools import dispatch

        return dispatch(self, token, name, args or {})

    # The Python API (tests, the CLI, the evaluation): one method per original tool, each just the registered tool.
    def search_memory(self, token: str | None, purpose: str, query: str, time_range: str | None = None, limit: int | None = None,
                      start: str | None = None, end: str | None = None, app: str | None = None) -> dict:
        return self.call_tool("search_memory", token, dict(purpose=purpose, query=query, time_range=time_range, limit=limit,
                                                           start=start, end=end, app=app))

    def recent_activity(self, token: str | None, purpose: str, time_range: str | None = None, limit: int | None = None,
                        start: str | None = None, end: str | None = None, app: str | None = None) -> dict:
        return self.call_tool("recent_activity", token, dict(purpose=purpose, time_range=time_range, limit=limit, start=start,
                                                             end=end, app=app))

    def find_workflows(self, token: str | None, purpose: str, q: str | None = None, limit: int | None = None) -> dict:
        return self.call_tool("find_workflows", token, dict(purpose=purpose, q=q, limit=limit))

    def get_workflow(self, token: str | None, purpose: str, workflow_id: str) -> dict:
        return self.call_tool("get_workflow", token, dict(purpose=purpose, workflow_id=workflow_id))

    def reconstruct_day(self, token: str | None, purpose: str, day: str | None = "today", limit: int | None = None) -> dict:
        return self.call_tool("reconstruct_day", token, dict(purpose=purpose, day=day, limit=limit))

    def activity_summary(self, token: str | None, purpose: str, start: str | None = None, end: str | None = None,
                         app: str | None = None, q: str | None = None, max_snippets: int | None = None,
                         max_snippet_chars: int | None = None) -> dict:
        return self.call_tool("activity_summary", token, dict(purpose=purpose, start=start, end=end, app=app, q=q,
                                                              max_snippets=max_snippets, max_snippet_chars=max_snippet_chars))

    def workflow_workspace(self, token: str | None, action: str, **kw) -> dict:
        return self.call_tool("workflow_workspace", token, {"action": action, **kw})

    def request_access(self, token: str | None, purpose: str, reason: str | None = None) -> dict:
        return self.call_tool("request_access", token, dict(purpose=purpose, reason=reason))

    def my_access(self, token: str | None) -> dict:
        return self.call_tool("my_access", token, {})

    # ------------------------------------------------------------------ the owner's lens (dry run, no receipt)
    def lens(self, agent_id: str, purpose: str, q: str | None = None, time_range: str | None = None,
             view_from: datetime | None = None, view_to: datetime | None = None, consent_id: str | None = None) -> dict:
        from .lens import lens

        return lens(self, agent_id, purpose, q, time_range, view_from, view_to, consent_id)
