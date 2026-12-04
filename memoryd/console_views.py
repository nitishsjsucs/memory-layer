"""Read-only views for the console that no single store answers: the Home summary, a Forget preview, receipt filters,
moment lookups by reference and whether a workflow is shared.

Nothing here writes to memory, the catalog or the ledger, so the console can preview a Forget or refresh Home as often
as it likes without changing anything. Everything returned is what the owner may already see through other routes
(their own memory, their catalog, their receipts); none of it goes to an agent.
"""

from __future__ import annotations

from datetime import datetime

from .db import from_us, iso, to_us
from .own_agents import kind, sql_kind
from .receipts import ReceiptStore
from .workflows import release as wfrel
from .workflows.catalog import REMOVED, Removal
from .workflows.evidence import cited_refs, parse_ts, stage_refs

HOME_ITEMS = 5  # the first few items of each "needs you" group (the counts are always whole)
TODAY_SCAN = 20_000  # receipts read back, newest first, to count today's requests


# ---------------------------------------------------------------------------------------------- workflows
def sharing(w: dict, live: dict | None = None) -> dict:
    """Whether outside agents can be given this workflow at all, by the same rule the gate applies (release.py), and
    why not. With `live` (the moments the record cites that still exist), also which steps could be released: a step
    whose evidence is gone (deleted or expired) never is."""
    shown, _held = wfrel.releasable([w])
    out = {"shared": bool(shown),
           "reason": None if shown else "archived" if w.get("archived") else (w.get("reviewStatus") or "unreviewed")}
    if live is not None:
        out["steps"] = [bool(refs) and refs <= live.keys() for refs in (stage_refs(s) for s in w.get("stages") or [])]
    return out


def _questions(w: dict) -> list[str]:
    return [*(w.get("openQuestions") or []), *(q for s in w.get("stages") or [] for q in s.get("openQuestions") or [])]


def _brief(w: dict) -> dict:
    return {"id": w["id"], "title": w.get("title"), "revision": w.get("revision"), "reviewStatus": w.get("reviewStatus") or "unreviewed",
            "reviewReset": w.get("reviewReset"), "evidenceDeleted": w.get("evidenceDeleted"),
            "evidenceExpired": w.get("evidenceExpired"), "textRemoved": w.get("textRemoved"), "userEditedAt": w.get("userEditedAt")}


def _removal_marked(w: dict) -> str | None:
    """When Forget, an exclusion or retention last changed this workflow in a way the owner has not acted on since:
    a reset review, or a marker newer than the owner's own last change. None when there is nothing to look at."""
    if (w.get("reviewReset") or {}).get("reason") == "evidence_deleted":
        return w["reviewReset"].get("at") or ""
    seen = w.get("userEditedAt") or ""
    marks = [m.get("at") or "" for m in (w.get("textRemoved"), w.get("evidenceExpired"), w.get("evidenceDeleted")) if m]
    latest = max(marks, default="")
    return latest if latest and latest > seen else None


def workflow_inbox(workflows: list[dict]) -> dict:
    """What in the catalog waits for the owner, each workflow in one group only (the most specific reason first):
    changed by the agents since the owner's review; changed by Forget, an exclusion or retention; new and not reviewed.
    Questions the agents asked are counted separately: a workflow can have questions in any state."""
    groups: dict[str, list] = {"changed": [], "evidence": [], "unreviewed": []}
    questions, n_questions = [], 0
    for w in workflows:
        if w.get("archived"):
            continue
        rr = (w.get("reviewReset") or {}).get("reason")
        marked = _removal_marked(w)
        if rr == "changed":
            groups["changed"].append(_brief(w))
        elif marked is not None:
            groups["evidence"].append({**_brief(w), "at": marked})
        elif (w.get("reviewStatus") or "unreviewed") == "unreviewed":
            groups["unreviewed"].append(_brief(w))
        qs = _questions(w)
        if qs:
            n_questions += len(qs)
            questions.append({"id": w["id"], "title": w.get("title"), "count": len(qs), "first": qs[0]})
    groups["evidence"].sort(key=lambda x: x["at"], reverse=True)
    out = {k: {"count": len(v), "items": v[:HOME_ITEMS]} for k, v in groups.items()}
    out["questions"] = {"count": n_questions, "workflows": len(questions), "items": questions[:HOME_ITEMS]}
    return out


# ---------------------------------------------------------------------------------------------- agents today
def agents_today(rt, since: datetime) -> list[dict]:
    """Per outside agent, its requests since `since`: how many, what kinds, what they got, the last one. Memory Layer's
    own agents and the owner's own actions are left out (own_agents.py). Reads receipts newest first and stops at the
    first one before `since`, so the cost is today's receipts, not the whole log."""
    names = {cid: (c.get("display_name", cid), c.get("status")) for cid, c in rt.clients.list().items()}
    start = iso(since)
    per: dict[str, dict] = {}
    rows = rt.ledger.receipts.db.conn().execute(
        "SELECT seq, ts, client_id, tool, purpose, decision, json_array_length(body, '$.released') AS n "
        "FROM receipts ORDER BY seq DESC LIMIT ?", (TODAY_SCAN,))
    for r in rows:
        if (r["ts"] or "") < start:
            break
        cid = r["client_id"]
        if kind(cid) != "agent":
            continue
        a = per.get(cid)
        if a is None:
            a = per[cid] = {"requests": 0, "allowed": 0, "refused": 0, "asked": 0, "released": 0, "tools": {},
                            "last": {"seq": r["seq"], "ts": r["ts"], "tool": r["tool"], "purpose": r["purpose"],
                                     "decision": r["decision"], "released": r["n"] or 0}}
        a["requests"] += 1
        a["released"] += r["n"] or 0
        a["tools"][r["tool"]] = a["tools"].get(r["tool"], 0) + 1
        d = r["decision"]
        a["allowed" if d == "allow" else "asked" if d == "pending" else "refused"] += 1
    ids = {cid for cid, (_, st) in names.items() if st == "active" and kind(cid) == "agent"} | set(per)
    out = []
    for cid in ids:
        name, st = names.get(cid, (cid, None))
        empty = {"requests": 0, "allowed": 0, "refused": 0, "asked": 0, "released": 0, "tools": {}, "last": None}
        out.append({"id": cid, "name": name, "status": st or "unknown", **per.get(cid, empty)})
    out.sort(key=lambda a: (a["last"] is None, -(a["last"] or {}).get("seq", 0), a["name"].lower()))
    return out


# ---------------------------------------------------------------------------------------------- Home
def home(rt) -> dict:
    """Everything the Home screen shows that /v1/status does not, in one read."""
    now = rt.clock()
    since = now.astimezone().replace(hour=0, minute=0, second=0, microsecond=0)
    names = {cid: c.get("display_name", cid) for cid, c in rt.clients.list().items()}
    pending = rt.ledger.consent.list("pending", now)
    consent = [{"id": c["id"], "client_id": c["client_id"], "agent_name": names.get(c["client_id"], c["client_id"]),
                "purpose": c["purpose"], "requested_at": c["requested_at"], "request_expires_at": c.get("request_expires_at"),
                "requests": c.get("requests", 1)} for c in pending]
    cat = rt.catalog.read()
    wfs = cat["workflows"]
    agents = rt.agents.status() if rt.agents is not None else None
    run = (agents or {}).get("run") or {}
    settings = (agents or {}).get("settings") or {}
    return {
        "now": iso(now), "today_from": iso(since),
        "needs_you": {"consent": {"count": len(consent), "items": consent[:HOME_ITEMS]}, **workflow_inbox(wfs)},
        "agents_today": agents_today(rt, since),
        "workflows": {
            "count": sum(1 for w in wfs if not w.get("archived")), "archived": sum(1 for w in wfs if w.get("archived")),
            "shared": sum(1 for w in wfs if sharing(w)["shared"]), "revision": cat["revision"],
            "checked_through": cat.get("checkedThrough"), "running": bool((agents or {}).get("running")),
            "enabled": bool(settings.get("enabled")), "schedule_hours": settings.get("schedule_hours"),
            "resumable": run.get("state") == "incomplete" or ((agents or {}).get("cycle") or {}).get("status") == "paused",
            "last_run": {k: run.get(k) for k in ("state", "started_at", "finished_at", "changes", "error")} if run else None,
        },
    }


# ---------------------------------------------------------------------------------------------- Forget preview
def _cited_items(w: dict):
    """Every cited item of a record, wherever it sits (the same places Forget scrubs)."""
    yield from w.get("evidence") or []
    yield from w.get("captureSequence") or []
    for t in (w.get("timing"), *(s.get("timing") for s in w.get("stages") or [])):
        for r in (t or {}).get("runs") or []:
            yield r.get("start") or {}
            yield r.get("end") or {}
    for s in w.get("stages") or []:
        yield from s.get("evidence") or []
        yield from s.get("procedure") or []
    for b in w.get("bottlenecks") or []:
        yield b.get("evidence") or {}


def _citations(v):
    """Every {timestamp, app} citation in an agent draft's payload, wherever the agent put it."""
    if isinstance(v, dict):
        if "timestamp" in v and "app" in v:
            yield v
        for x in v.values():
            yield from _citations(x)
    elif isinstance(v, list):
        for x in v:
            yield from _citations(x)


def _cites_range(payload, start: datetime, end: datetime) -> bool:
    for c in _citations(payload):
        t = parse_ts(c.get("timestamp"))
        if t is not None and start <= t <= end:
            return True
    return False


def forget_preview(rt, start: datetime, end: datetime) -> dict:
    """What Forget of [start, end] would remove, computed with the same selections Forget uses (any moment whose span
    overlaps the range; a cited item inside the range or resting on one of those moments), and changing nothing.
    The agents' prose is not previewed: which words go depends on what the rest of memory still holds."""
    if start >= end:
        raise ValueError("from must be before to")
    span = (to_us(end), to_us(start))
    conn = rt.index.db.conn()
    by_source = {r[0]: r[1] for r in conn.execute(
        "SELECT source, count(*) FROM moments WHERE ts <= ? AND coalesce(last_ts, ts) >= ? GROUP BY source", span)}
    lo, hi = conn.execute("SELECT min(ts), max(coalesce(last_ts, ts)) FROM moments WHERE ts <= ? AND coalesce(last_ts, ts) >= ?",
                          span).fetchone()
    cat = rt.catalog
    doomed = cat.sources.doomed(start, end, set())[0] if cat.sources is not None else set()
    rm = Removal("forget", span=(start, end), doomed=doomed)
    workflows = []
    for w in cat.workflows():
        hit = {i.get("ref") or i.get("timestamp") for i in _cited_items(w) if rm.status(i) == REMOVED}
        if not hit:
            continue
        left = cited_refs(w) - hit
        workflows.append({"id": w["id"], "title": w.get("title"), "archived": bool(w.get("archived")),
                          "reviewStatus": w.get("reviewStatus") or "unreviewed", "shared": sharing(w)["shared"],
                          "moments": len(hit), "deleted": not left,
                          "skill": rt.drafts.skill(w["id"]) is not None if rt.drafts is not None else False,
                          "guide": rt.drafts.guide(w["id"]) is not None if rt.drafts is not None else False})
    drafts = (cat.workspace().get("drafts") or {}).values()
    stars = [s for s in cat.stars() if _overlaps(s, start, end)]
    return {
        "from": iso(start), "to": iso(end), "moments": sum(by_source.values()), "by_source": by_source,
        "first": iso(from_us(lo)) if lo is not None else None, "last": iso(from_us(hi)) if hi is not None else None,
        "workflows": workflows, "agent_drafts": sum(1 for d in drafts if _cites_range(d.get("payload"), start, end)),
        "stars": len(stars), "agents_running": bool(rt.agents is not None and rt.agents.running()),
        # skill learning: the learned skill drafts this Forget deletes, by name, so the owner is told which
        "skills": rt.skills.forget_preview(start, end) if getattr(rt, "skills", None) is not None else [],
        # the items the owner shared with a team that this Forget withdraws (team/service.py forget_preview)
        "team": rt.team.forget_preview(start, end, {w["id"] for w in workflows}, doomed) if getattr(rt, "team", None) is not None else [],
    }


def _overlaps(star: dict, start: datetime, end: datetime) -> bool:
    """The same test Forget uses for stars (a star it cannot read is removed, so it counts here too)."""
    a, b = parse_ts(star.get("start")), parse_ts(star.get("end"))
    return a is None or b is None or (a <= end and b >= start)


# ---------------------------------------------------------------------------------------------- receipts and moments
def read_receipts(rt, limit: int, *, client_id: str | None = None, decision: str | None = None, who: str | None = None,
                  workflow: str | None = None, consent: str | None = None, tool: str | None = None) -> list[dict]:
    """Receipts newest first, filtered. `who` is agent, memory_layer or owner (own_agents.py); `workflow` matches the
    workflow a receipt was derived from (get_workflow), published (the agents' workspace) or drafted (the owner);
    `consent` matches requests that filed it and reads made under it."""
    where, params = [], []
    for col, val in (("client_id", client_id), ("decision", decision), ("tool", tool)):
        if val:
            where.append(f"{col} = ?")
            params.append(val)
    if who:
        cond, p = sql_kind(who)
        where.append(cond)
        params += p
    if workflow:
        where.append("(json_extract(body, '$.derived_from.workflow') = ? OR json_extract(body, '$.derived_from.workflow_id') = ? "
                     "OR json_extract(body, '$.workflow_id') = ?)")
        params += [workflow] * 3
    if consent:
        where.append("(json_extract(body, '$.consent_id') = ? OR json_extract(body, '$.grant') = ?)")
        params += [consent, f"consent:{consent}"]
    cond = ("WHERE " + " AND ".join(where)) if where else ""
    sql = f"SELECT body, prev_hash, record_hash FROM receipts {cond} ORDER BY seq DESC LIMIT ?"
    return [ReceiptStore._row(r) for r in rt.ledger.receipts.db.conn().execute(sql, [*params, limit])]


def resolve_refs(rt, refs: list[str]) -> dict[str, dict]:
    """Where each reference is in memory now: the moment's id, its own ref and time. A ref merged into another moment
    resolves to that moment; a ref memory no longer holds (forgotten, excluded, expired) is left out."""
    refs = [r for r in dict.fromkeys(refs) if r][:500]
    out: dict[str, dict] = {}
    if not refs:
        return out
    conn = rt.index.db.conn()
    qs = ",".join("?" * len(refs))
    for r in conn.execute(f"SELECT ref, id, ts FROM moments WHERE ref IN ({qs})", refs):
        out[r["ref"]] = {"id": r["id"], "ref": r["ref"], "ts": iso(from_us(r["ts"]))}
    for r in conn.execute(f"SELECT mr.ref AS alias, m.id, m.ref, m.ts FROM merged_refs mr JOIN moments m ON m.id = mr.moment_id "
                          f"WHERE mr.ref IN ({qs})", refs):
        out.setdefault(r["alias"], {"id": r["id"], "ref": r["ref"], "ts": iso(from_us(r["ts"]))})
    return out
