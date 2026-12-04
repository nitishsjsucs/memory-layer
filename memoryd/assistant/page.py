"""The page the owner has open, as the assistant's model is given it.

The console sends only the page's identity (which screen, and the workflow, moment, day, agent or receipt it shows),
never its rendered text. memoryd builds the page context from that identity, here, with the assistant's own grant:
  - a workflow is shaped exactly as get_workflow shapes it for the assistant (workflows/release.py): only what its scope
    can see, through one Release (masked, granted fields only), each cited moment listed;
  - a moment is released whole through the same Release, or not at all when it is outside the assistant's scope;
  - an agent's page is its name, status and access (the policy's words, no memory); a receipt's page is the receipt's
    references and counts (receipts never hold text).
So every moment the page context copies is known by reference (and goes on the turn's receipt and into its `refs`,
for Forget), nothing outside the assistant's grant reaches the model even though the owner's own view shows it, and
the text is masked like any release. The result is JSON, at most MAX_CHARS characters, as the reference design attaches
the page. Pixels are never part of it: a moment's frame is the owner's alone.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field, replace
from datetime import date

from ..gate import Release
from ..policy import Grant, scope_lines
from ..scope import in_scope
from ..workflows import release as wfrel

MAX_CHARS = 42_000
SCREENS = {"home": "Home", "workflows": "Workflows", "memory": "Memory", "agents": "Agents", "receipts": "Receipts"}
_SCREEN = re.compile(r"^[a-z][a-z0-9-]{0,30}$")
_TEXT_ID = re.compile(r"^[A-Za-z0-9_.:\-]{1,80}$")
RECEIPT_FIELDS = ("seq", "ts", "tool", "client_id", "purpose", "decision", "reason", "grant", "masked", "withheld", "budget",
                  "scope", "range", "workflow_id", "sent_to_model", "model")
MAX_RECEIPT_REFS = 50


@dataclass
class Page:
    where: dict  # the identity, cleaned: kept with the turn (identifiers only)
    text: str  # what the model is given: masked JSON
    released: list[dict] = field(default_factory=list)  # [{ref, ts, chars}]: the moments the text was built from
    masked: dict = field(default_factory=dict)
    note: str | None = None  # what was left out, for the model and the owner


def clean(raw) -> dict:
    """The page identity the console sent, reduced to known identifiers. Anything else is dropped, never echoed."""
    raw = raw if isinstance(raw, dict) else {}
    out: dict = {}
    screen = raw.get("screen")
    out["screen"] = screen if isinstance(screen, str) and _SCREEN.match(screen) else "home"
    for k in ("workflow_id", "ref", "agent_id", "tab"):
        v = raw.get(k)
        if isinstance(v, str) and _TEXT_ID.match(v):
            out[k] = v
    day = raw.get("day")
    if isinstance(day, str):
        try:
            out["day"] = date.fromisoformat(day).isoformat()
        except ValueError:
            pass
    seq = raw.get("receipt_seq")
    if isinstance(seq, int) and not isinstance(seq, bool) and seq > 0:
        out["receipt_seq"] = seq
    q = raw.get("q")
    if isinstance(q, str) and q.strip():
        out["q"] = q.strip()[:200]  # the owner's own search words: masked before they are sent
    return out


def _first_workflow(rt) -> str | None:
    """What the Workflows screen shows when no workflow is named: the catalog's first current workflow."""
    w = next((w for w in rt.catalog.workflows() if not w.get("archived")), None) if rt.catalog is not None else None
    return w["id"] if w else None


def build(rt, g: Grant, where: dict) -> Page:
    """The page context for one turn (see the module docstring). `where` comes from `clean`."""
    policy = rt.policy()
    page_g = replace(g, max_chars=MAX_CHARS - 4_000)  # room for keys and punctuation inside MAX_CHARS
    rel = Release(page_g, stored=True)
    lo, hi = rt.gate.window(g, None)
    screen = where.get("screen", "home")
    body: dict = {"screen": SCREENS.get(screen, screen)}
    notes: list[str] = []

    wid = where.get("workflow_id")
    if screen == "workflows" and not wid and where.get("tab") in (None, "catalog"):
        wid = _first_workflow(rt)
    if wid and rt.catalog is not None:
        w = rt.catalog.get(wid)
        if w is None:
            notes.append("The workflow the owner has open is no longer in the catalog.")
        else:
            visible = wfrel.visible_refs(rt.index, [w], g, lo, hi, policy.ingest.exclude)
            item = wfrel.release_workflow(w, g, visible, rel, detail=True) if wfrel.shown(w, visible) else None
            if item is None:
                notes.append("The workflow the owner has open cites only memory outside your access; it is not attached.")
            else:
                item.setdefault("review", "reviewed by the owner" if w.get("reviewStatus") == "reviewed" else wfrel.NOT_REVIEWED_MARK)
                if w.get("archived"):
                    item["archived"] = True
                body["workflow"] = item

    ref = where.get("ref")
    if ref:
        m = rt.index.moments_by_refs([ref]).get(ref)
        ok = m is not None and in_scope(m, g, lo, hi, policy.ingest.exclude)[0]
        item = rel.moment(m, m.text) if ok else None
        if item is None:
            notes.append("The moment the owner has open is gone or outside your access; it is not attached.")
        else:
            body["moment"] = {**item, "ref": m.ref}

    if where.get("day"):
        body["day"] = where["day"]
    if where.get("q"):
        q = rel.put(where["q"], 200)
        if q:
            body["search"] = q
    if where.get("tab"):
        body["tab"] = where["tab"]

    aid = where.get("agent_id")
    if aid:
        c = rt.clients.list().get(aid)
        if c is not None:
            grants = policy.grants.get(aid, {})
            body["agent"] = {"id": aid, "name": rel.put(c.get("display_name") or aid, 100) or aid, "status": c.get("status"),
                             "access": {p: scope_lines(gr) for p, gr in sorted(grants.items())}}

    seq = where.get("receipt_seq")
    if seq:
        r = rt.ledger.receipts.get(seq)
        if r is not None:
            shown = {k: r[k] for k in RECEIPT_FIELDS if r.get(k) is not None}
            released = r.get("released") or []
            shown["released"] = [{"ref": x.get("ref"), "chars": x.get("chars")} for x in released[:MAX_RECEIPT_REFS]]
            if len(released) > MAX_RECEIPT_REFS:
                shown["released_more"] = len(released) - MAX_RECEIPT_REFS
            body["receipt"] = shown

    note = " ".join(notes) or None
    if note:
        body["left_out"] = note
    text = json.dumps(body, ensure_ascii=False, separators=(",", ":"))
    if len(text) > MAX_CHARS:  # never reached with the budget above; a hard stop all the same
        text = text[:MAX_CHARS]
    return Page(where, text, list(rel.released), dict(rel.masked), note)
