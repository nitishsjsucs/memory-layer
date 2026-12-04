"""Tools that read moments: search_memory, recent_activity, activity_summary and reconstruct_day.

Each reads only inside the caller's grant (compiled into the SQL query), releases through `Release` (masked, granted
fields only, within the budget) and ends with one receipt that lists what was released and what was withheld.
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta, timezone

from ..gate import WITHHELD_NOTE, Call, Release, narrow
from ..policy import Grant, Policy
from ..retrieval import Candidate, Retrieved, RetrievalError
from ..scope import compile_scope
from ..workflows import release as wfrel
from ..workflows.activity import activity_summary as _activity_summary, sessions as _sessions
from .registry import Arg, Label, Tool, has

BOUND = "Optional ISO time; narrows the window and never widens your access."
APP = Arg("app", str, "Optional: only this app (or audio). Never widens your access.")
LIMIT = Arg("limit", int, "Optional maximum number of snippets (your grant may allow fewer).", ge=1, le=50)


def search(gate, g: Grant, policy: Policy, query: str, start: datetime, end: datetime, cap: int,
           chronological: bool = False) -> tuple[Retrieved, Release]:
    """Ranked moments for a query inside the grant, released (the best `cap`, oldest first when `chronological`).
    The owner's lens runs exactly this, so it shows what an agent gets."""
    r = gate.retriever.retrieve(g, query, start, end, policy.ingest.exclude, cap + 1)
    hits = sorted(r.hits[:cap], key=lambda c: c.moment.ts) + r.hits[cap:] if chronological else r.hits
    return r, Release(g, stored=gate.index is not None).moments(hits, cap)  # no index: moments straight from capture


def _moments(call: Call, query: str, purpose: str, time_range, limit, start, end, app, *, chronological: bool) -> dict:
    if call.admit(purpose, query=query).decision != "allow":
        return call.refuse()
    gate, policy = call.gate, call.policy
    g = narrow(call.grant, app)
    forward = chronological and bool(start) and gate.index is not None  # read forward from an explicit start
    lo, hi = gate.window(g, time_range, start, end)
    cap = min(limit or g.max_items, g.max_items)
    try:
        if forward:
            w = gate.index.read_window(compile_scope(g, lo, hi, policy.ingest.exclude), limit=cap + 1, keep="oldest")
            r = Retrieved([Candidate(m, m.text, 0.0) for m in w.moments], Counter(), "index_window")
            rel = Release(g).moments(r.hits, cap)
        else:
            r, rel = search(gate, g, policy, query, lo, hi, cap, chronological)
    except RetrievalError as e:
        return call.fail(e.reason, str(e))
    return call.allow(rel, scope=(lo, hi), retrieval=r.mode, items_max=g.max_items, withheld=r.withheld, at_least=r.withheld_capped,
                      note=WITHHELD_NOTE if r.withheld else None)


def search_memory(call: Call, query: str, purpose: str, time_range=None, limit=None, start=None, end=None, app=None) -> dict:
    return _moments(call, query, purpose, time_range, limit, start, end, app, chronological=False)


def recent_activity(call: Call, purpose: str, time_range=None, limit=None, start=None, end=None, app=None) -> dict:
    """Without bounds: the most recent moments ("what was I just doing"). With a start: forward from it, in order."""
    tr = time_range or (None if (start or end) else "last_hour")
    return _moments(call, "", purpose, tr, limit, start, end, app, chronological=True)


def activity_summary(call: Call, purpose: str, start=None, end=None, app=None, q=None, max_snippets=None, max_snippet_chars=None) -> dict:
    if call.admit(purpose, query=f"activity_summary {start or ''} {end or ''} {q or ''}").decision != "allow":
        return call.refuse()
    gate, policy = call.gate, call.policy
    if gate.index is None:
        return call.fail("memory_unavailable")
    g = narrow(call.grant, app)
    lo, hi = gate.window(g, None if (start or end) else "last_7d", start, end)
    scope = compile_scope(g, lo, hi, policy.ingest.exclude)
    read = gate.index.read_window(scope, lo, hi)
    seen = gate.index.classify_window(scope, lo, hi)
    hidden = Counter(m["reason"] for m in seen.items if not m["visible"])
    rel = Release(g)
    stars = gate.catalog.stars() if gate.catalog is not None else []
    summary = _activity_summary(read.moments, lo, hi, rel, stars, max_snippets=max(1, min(max_snippets or 8, 12)),
                                max_snippet_chars=max(160, min(max_snippet_chars or 500, 1200)), q=q)
    rel.items = [summary]
    out = call.allow(rel, scope=(lo, hi), retrieval="derived", items_max=1, withheld=hidden, at_least=seen.truncated,
                     derived={"moments": len(read.moments)}, read=read)
    out["summary"] = out.pop("items")[0]
    return out


def _session_items(sessions: list[dict], rel: Release, cap: int) -> None:
    """A day's work sessions: times, apps, the workflow each belongs to, and its first moment as evidence. Each session
    is one entry, whole or left out (the answer is then truncated); only the fields the grant releases appear."""
    rel.truncated = rel.truncated or len(sessions) > cap
    f = rel.fields
    for s in sessions[:cap]:
        m = s["first"]
        e = rel.entry({"workflow": (s.get("workflow"), 160, None), "apps": (s["apps"], 80, "app"),
                       "window": (m.window, 100, "window"), "text": (m.text, 160, "text")})
        if e is None:
            continue
        item: dict = {"minutes": s["minutes"], "moments": s["moments"]}
        if "workflow" in e:  # only a session that belongs to a reviewed workflow has one
            item.update(workflow=e["workflow"], workflow_id=s.get("workflow_id"))
        if "time" in f:
            item["from"], item["to"] = s["start"], s["end"]
        if "apps" in e:
            item["apps"] = e["apps"]
        first = {k: e[k] for k in ("window", "text") if k in e}
        if first:
            item["first"] = first
            rel.cite(m, chars=sum(len(v) for v in first.values()))
        rel.items.append(item)


def _day(day: str | None, now: datetime):
    local_now = now.astimezone()
    if day in (None, "", "today"):
        return local_now.date(), local_now.tzinfo
    if day == "yesterday":
        return local_now.date() - timedelta(days=1), local_now.tzinfo
    try:
        return datetime.strptime(day, "%Y-%m-%d").date(), local_now.tzinfo
    except ValueError:
        return local_now.date(), local_now.tzinfo


def reconstruct_day(call: Call, purpose: str, day="today", limit=None) -> dict:
    if call.admit(purpose, query=f"reconstruct_day {day or ''}").decision != "allow":
        return call.refuse()
    gate, policy = call.gate, call.policy
    if gate.index is None:
        return call.fail("memory_unavailable")
    g = call.grant
    d, tz = _day(day, gate.clock())
    start, end = gate.window(g, None)
    day_start = datetime.combine(d, datetime.min.time(), tzinfo=tz).astimezone(timezone.utc)
    day_from, day_to = max(start, day_start), min(end, day_start + timedelta(days=1))
    hidden, sessions, wfs, held, read, capped = Counter(), [], [], {}, None, False
    if day_from < day_to:
        scope = compile_scope(g, day_from, day_to, policy.ingest.exclude)
        seen = gate.index.classify_window(scope, day_from, day_to)
        hidden, capped = Counter(m["reason"] for m in seen.items if not m["visible"]), seen.truncated
        read = gate.index.read_window(scope, day_from, day_to)
        sessions = _sessions(read.moments, limit=200)
        if gate.catalog is not None:
            lo, hi = gate.window(g, None)
            wfs, held = wfrel.releasable(gate.catalog.workflows())  # held: not used as labels until reviewed
            visible = wfrel.visible_refs(gate.index, wfs, g, lo, hi, policy.ingest.exclude)
            for s in sessions:
                w = wfrel.label_session(wfs, s["start"], s["end"], visible)
                s["workflow"], s["workflow_id"] = (w["title"], w["id"]) if w else (None, None)
    cap = min(limit or g.max_items, g.max_items)
    rel = Release(g)
    _session_items(sessions, rel, cap)
    derived = {"sessions": len(sessions), "workflows": len(wfs), "day": d.isoformat(),
               "workflows_not_reviewed": len(held)}  # here, not under withheld: withheld counts moments
    scope_ = (day_from, day_to) if day_from < day_to else (start, end)
    return call.allow(rel, scope=scope_, retrieval="derived", items_max=cap, withheld=hidden, at_least=capped, derived=derived, read=read)


def _reading_label(base: str, prep: str = "in") -> tuple[Label, ...]:
    """A reading label that names the app when the call narrowed to one (an app name is not content: it stays)."""
    return (Label(f"{base} {prep} {{app}}", f"{base} {prep} {{app}}", when=has("app")), Label(base, base))


TOOLS = (
    Tool(
        name="search_memory",
        description="Search the user's memory for one declared purpose. Returns minimised, masked snippets, consent_pending, or a reasoned denial.",
        summary="answer a question from the user's memory.",
        args=(Arg("query", str, "What to look for, in plain words or keywords.", required=True),
              Arg("purpose", str, "Why you need it, e.g. coding_help or meeting_recap. Must be a purpose you hold or can request.", required=True),
              Arg("time_range", str, "Optional: last_hour, today, last_24h or last_7d. Never widens your access."),
              LIMIT, Arg("start", str, BOUND), Arg("end", str, BOUND), APP),
        handler=search_memory,
        labels=(Label("Searching memory for “{query}”", "Searching memory", cut=50),),
    ),
    Tool(
        name="recent_activity",
        description="The user's moments for one purpose, oldest first: the most recent ones (\"what was I just doing\"), or, with a start,\n"
                    "everything from that time forward.",
        summary="\"what was I just doing\", or with start (and end) a session read in full, in order.",
        args=(Arg("purpose", str, "Why you need it, e.g. coding_help or meeting_recap.", required=True),
              Arg("time_range", str, "last_hour (the default without start or end), today, last_24h or last_7d. Never widens your access."),
              LIMIT, Arg("start", str, "Optional ISO time: read forward from here, in order (a session in full)."), Arg("end", str, BOUND), APP),
        handler=recent_activity,
        labels=_reading_label("Reading a work session"),
    ),
    Tool(
        name="activity_summary",
        description="Where an interval's time went: apps and active minutes, windows, work sessions, key texts spread across days, an audio\n"
                    "summary, snippets and the user's starred sessions. Read it first, then read sessions in full with recent_activity.",
        summary="where an interval's time went (apps, windows, sessions, key texts).",
        args=(Arg("purpose", str, "Why you need it, e.g. workflow_mapping.", required=True),
              Arg("start", str, "ISO start of the interval (default: the last 7 days)."), Arg("end", str, BOUND),
              Arg("app", str, "Optional: only this app."), Arg("q", str, "Optional words every included moment must contain."),
              Arg("max_snippets", int, "Optional: how many snippets (default 8).", ge=1, le=12),
              Arg("max_snippet_chars", int, "Optional: the longest snippet, in characters (default 500).", ge=160, le=1200)),
        handler=activity_summary,
        labels=_reading_label("Reading the activity overview", "for"),
    ),
    Tool(
        name="reconstruct_day",
        description="One day of the user's work for one purpose, as work sessions in order, each named by the workflow it belongs to.",
        summary="what a day was spent on, as work sessions named by their workflow.",
        args=(Arg("purpose", str, "Why you need it, e.g. workflow_mapping.", required=True),
              Arg("day", str, "today (default), yesterday, or a date as YYYY-MM-DD inside your access window.", default="today"),
              Arg("limit", int, "Optional maximum number of work sessions.", ge=1, le=50)),
        handler=reconstruct_day,
        labels=(Label("reconstruct day", "reconstruct day"),),
    ),
)
