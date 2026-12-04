"""Activity overview: the deterministic part of workflow discovery. Finding and describing workflows is the agents' job.

This module only gives them (and the owner) a map of where time went, the way a recorder's activity summary does:
1. Work sessions. Screen and input moments that name the same identifier (an order, a ticket, a version: the "case id"
   of process mining) on the same day within 3 hours belong together. So do moments within 30 minutes that share a
   rare word (one in at most 3 moments, such as a pull request's title), unless that would join different cases of the
   same kind. Time alone never joins moments: people switch tasks constantly.
2. activity_summary(): apps and minutes, windows, key texts spread across days, an audio summary, snippets and the
   owner's starred sessions for an interval. Agents use it to choose what to read in full.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from urllib.parse import parse_qsl, unquote, urlsplit

from ..capture import Moment
from ..db import iso

CASE_SPAN = timedelta(hours=3)
RARE_MAX = 3  # a word is rare when at most this many moments contain it
RARE_SPAN = timedelta(minutes=30)  # steps sharing a rare word join only this close together
VISUAL = ("screen", "input")

_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_AMOUNT = re.compile(r"\$\d[\d,]*(?:\.\d+)?")
_VERSION = re.compile(r"\bv\d+(?:\.\d+){1,3}\b")
_DIGITS = re.compile(r"\d+")
_HASHY = re.compile(r"(?=[A-Za-z0-9_-]*\d)[A-Za-z0-9_-]{16,}")
_CASE_ID = re.compile(r"\b[A-Z]{2,}-\d{2,}\b|#\d{3,}\b|\bv\d+(?:\.\d+){1,3}\b")
_IGNORED_QUERY = re.compile(r"^(utm_.*|ref|fbclid|gclid)$")
_WORD = re.compile(r"[a-z][a-z'-]{3,}")
_COMMON = set(
    "this that with from have will your what when where which there their about would could should into than then them "
    "they were been being just also only more most some such very here open close page window file view new".split())


def template(s: str) -> str:
    """The text with what changes between cases replaced: emails, amounts, versions, numbers, long ids."""
    s = _EMAIL.sub("[EMAIL]", s or "")
    s = _AMOUNT.sub("$X", s)
    s = _VERSION.sub("vX.Y.Z", s)
    s = _HASHY.sub("ID", s)
    return _DIGITS.sub("N", s)


def url_template(url: str) -> str:
    p = urlsplit(url)
    host = (p.hostname or "").lower().removeprefix("www.")
    path = "/".join(template(unquote(seg)) for seg in p.path.split("/")).rstrip("/")
    names = sorted({k for k, _ in parse_qsl(p.query, keep_blank_values=True) if not _IGNORED_QUERY.match(k)})
    return host + path + ("?" + "&".join(names) if names else "")


def step_key(m: Moment) -> str:
    return url_template(m.url) if m.url else f"{m.app or '?'} · {template(m.window or '')}"


def case_ids(m: Moment) -> set[str]:
    return set(_CASE_ID.findall(f"{m.window or ''} {m.text} {m.url or ''}"))


def _words(m: Moment) -> set[str]:
    return {w for w in _WORD.findall(f"{m.window or ''} {m.text[:400]}".lower()) if w not in _COMMON}


def _kind(case_id: str) -> str:
    return case_id[0] if case_id[0] in "#v" else case_id.split("-")[0]


def _conflict(a: set[str], b: set[str]) -> bool:
    """Both name a case of the same kind, and not the same one (ORD-1 next to ORD-2)."""
    ka, kb = defaultdict(set), defaultdict(set)
    for x in a:
        ka[_kind(x)].add(x)
    for x in b:
        kb[_kind(x)].add(x)
    return any(not (ka[k] & kb[k]) for k in ka.keys() & kb.keys())


def _local_day(ts: datetime) -> date:
    return ts.astimezone().date()


# ---------------------------------------------------------------------------------------------- runs
@dataclass
class Step:
    moment: Moment
    key: str
    ids: set[str]


@dataclass
class Run:
    steps: list[Step]
    occ: list[tuple[str, int]] = field(default_factory=list)  # (key, n-th time this key appears in the run)

    def __post_init__(self):
        seen: Counter = Counter()
        for s in self.steps:
            seen[s.key] += 1
            self.occ.append((s.key, seen[s.key]))

    @property
    def keys(self) -> set[str]:
        return {s.key for s in self.steps}

    @property
    def start(self) -> datetime:
        return self.steps[0].moment.ts

    @property
    def end(self) -> datetime:
        return self.steps[-1].moment.ts

    @property
    def day(self) -> date:
        return _local_day(self.start)

    @property
    def ids(self) -> list[str]:
        out: list[str] = []
        for s in self.steps:
            out += [i for i in sorted(s.ids) if i not in out]
        return out


def runs_of(moments: list[Moment]) -> list[Run]:
    """Group screen and input moments into runs: one case of some piece of work each."""
    steps = [Step(m, step_key(m), case_ids(m)) for m in sorted((m for m in moments if m.source in VISUAL), key=lambda m: m.ts)]
    parent = list(range(len(steps)))
    comp_ids = [set(s.ids) for s in steps]

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def union(i: int, j: int) -> None:
        a, b = find(i), find(j)
        if a != b:
            parent[b] = a
            comp_ids[a] |= comp_ids[b]

    def link(j: int, i: int) -> None:
        a, b = steps[j].moment.ts, steps[i].moment.ts
        if abs(b - a) <= RARE_SPAN and _local_day(a) == _local_day(b) and not _conflict(comp_ids[find(j)], comp_ids[find(i)]):
            union(j, i)

    last_seen: dict[str, int] = {}
    for i, s in enumerate(steps):  # the same case id, earlier the same day
        for x in s.ids:
            j = last_seen.get(x)
            if j is not None and s.moment.ts - steps[j].moment.ts <= CASE_SPAN and _local_day(steps[j].moment.ts) == _local_day(s.moment.ts):
                union(j, i)
            last_seen[x] = i
    words = [_words(s.moment) for s in steps]
    df = Counter(w for ws in words for w in ws)
    last_word: dict[str, int] = {}
    for i, ws in enumerate(words):  # a rare word shared with an earlier step
        for w in sorted(ws):
            if 2 <= df[w] <= RARE_MAX:
                j = last_word.get(w)
                if j is not None:
                    link(j, i)
                last_word[w] = i
    groups: dict[int, list[Step]] = defaultdict(list)
    for i, s in enumerate(steps):
        groups[find(i)].append(s)
    return sorted((Run(sorted(g, key=lambda s: s.moment.ts)) for g in groups.values()), key=lambda r: r.start)




# ---------------------------------------------------------------------------------------------- the overview agents read
IDLE_GAP = timedelta(minutes=5)  # a longer gap between moments is not active time


def _minutes(moments: list[Moment]) -> tuple[float, Counter, Counter]:
    """Active minutes in total, per app and per (app, window): time to the next moment, unless the gap is idle."""
    total, per_app, per_window = 0.0, Counter(), Counter()
    visual = [m for m in moments if m.source in VISUAL]
    for a, b in zip(visual, visual[1:] + [None]):
        gap = (b.ts - a.ts) if b is not None else timedelta(minutes=1)
        mins = (gap if gap <= IDLE_GAP else timedelta(minutes=1)).total_seconds() / 60
        total += mins
        per_app[a.app or "?"] += mins
        per_window[(a.app or "?", a.window or "")] += mins
    return total, per_app, per_window


def _spread(items: list, n: int) -> list:
    if len(items) <= n:
        return items
    step = len(items) / n
    return [items[int(i * step)] for i in range(n)]


def sessions(moments: list[Moment], limit: int = 40) -> list[dict]:
    runs = runs_of(moments)
    out = []
    for r in runs:
        first = r.steps[0].moment
        out.append({"start": iso(r.start), "end": iso(r.end), "minutes": round((r.end - r.start).total_seconds() / 60),
                    "apps": list(dict.fromkeys(s.moment.app for s in r.steps if s.moment.app)), "moments": len(r.steps),
                    "ids": r.ids[:4], "first": first})
    return _spread(out, limit)


def activity_summary(moments: list[Moment], start: datetime, end: datetime, rel, stars: list[dict] | None = None, *,
                     max_snippets: int = 8, max_snippet_chars: int = 500, q: str | None = None) -> dict:
    """Where the interval's time went, for an agent deciding what to read.

    Everything goes out through `rel` (gate.Release): each entry (an app, a session, a window, a text) whole or not at
    all, with only the fields the grant releases, masked and charged to the agent's budget; `rel.cite` records the
    moments texts came from. A section that needs a field the grant does not release (window titles, speakers) is left
    out. The budget is spent in order of value for the size, so a small one yields the whole outline (apps, then
    sessions with their apps and case ids) before windows, key texts, audio and snippets."""
    f = rel.fields
    moments = sorted(moments, key=lambda m: m.ts)
    if q:
        words = [w for w in q.lower().split() if w]
        moments = [m for m in moments if all(w in f"{m.text} {m.window or ''} {m.url or ''}".lower() for w in words)]
    total, per_app, per_window = _minutes(moments)
    by_app: dict[str, list[Moment]] = defaultdict(list)
    for m in moments:
        if m.source in VISUAL:
            by_app[m.app or "?"].append(m)

    def when(*pairs) -> dict:
        return {k: iso(t) if isinstance(t, datetime) else t for k, t in pairs} if "time" in f else {}

    def text_item(m: Moment, chars: int) -> dict | None:
        e = rel.entry({"text": (m.text, chars, "text"), "app": (m.app, 80, "app"), "window": (m.window, 160, "window"),
                       "speaker": (m.speaker, 80, "speaker")})
        if not e or not e.get("text"):
            return None
        rel.cite(m, chars=sum(len(v) for v in e.values()))  # every character it released
        return {**when(("timestamp", m.ts)), **({"source": m.source} if "source" in f else {}), **e}

    out: dict = {"time_range": {"start": iso(start), "end": iso(end)}, "data_status": "ok" if moments else "no_capture_in_range",
                 "total_moments": len(moments), "total_active_minutes": round(total, 1)}
    # 1. the outline: apps and minutes, then work sessions with their apps and case ids
    if "app" in f:
        out["apps"] = [{"name": e["name"], "moments": len(ms), "minutes": round(per_app[a], 1),
                        **when(("first_seen", ms[0].ts), ("last_seen", ms[-1].ts))}
                       for a, ms in sorted(by_app.items(), key=lambda kv: -per_app[kv[0]]) if (e := rel.entry({"name": (a, 80, "app")}))]
    sess = []
    for x in sessions(moments):
        e = rel.entry({"apps": (x["apps"], 80, "app"), "ids": (x["ids"], 40, "text")})
        if e is not None:
            sess.append({**when(("start", x["start"]), ("end", x["end"])), "minutes": x["minutes"], **({"apps": e["apps"]} if "apps" in e else {}),
                         "moments": x["moments"], "ids": e["ids"]})
    # 2. windows (only with their titles), key texts, audio, snippets
    if "window" in f:
        out["windows"] = [{**e, "minutes": round(mins, 1)} for (a, w), mins in per_window.most_common(30)
                          if w and (e := rel.entry({"app": (a, 80, "app"), "window": (w, 160, "window")})) and e.get("window")]
    groups: dict[tuple, Moment] = {}
    for m in moments:
        if m.source in VISUAL and len(m.text.strip()) >= 20:
            groups.setdefault((m.ts.astimezone().date(), m.app, m.window), m)
    key_texts = [x for m in _spread(list(groups.values()), 20) if (x := text_item(m, 240))]
    audio = [m for m in moments if m.source == "audio"]
    audio_summary: dict = {"segment_count": len(audio)}
    if "speaker" in f:
        audio_summary["speakers"] = [x for sp in sorted({m.speaker for m in audio if m.speaker}) if (x := rel.put(sp, 80, "speaker"))]
    audio_summary["top_transcriptions"] = [x for m in _spread(audio, 5) if (x := text_item(m, 200))]
    seen, screen, spoken = set(), [], []
    for m in reversed(moments):
        key = m.text.strip().lower()
        if len(key) < 20 or key in seen:
            continue
        seen.add(key)
        (spoken if m.source == "audio" else screen).append(m)
    half = max(1, max_snippets // 2)
    picks = _spread(screen, max_snippets - min(half, len(spoken))) + _spread(spoken, half)
    snippets = [x for m in sorted(picks, key=lambda m: m.ts, reverse=True) if (x := text_item(m, max_snippet_chars))]
    starred = []
    for x in [x for x in stars or [] if x["start"] <= iso(end) and x["end"] >= iso(start)][:10]:
        note = rel.put(x.get("note"), 400) if x.get("note") else None
        if not x.get("note") or note:  # a starred session whose note did not fit is left out, not shown without it
            starred.append({**x, "note": note} if note else {k: v for k, v in x.items() if k != "note"})
    out.update(sessions=sess, key_texts=key_texts, audio_summary=audio_summary, snippets=snippets, starred_sessions=starred,
               starred_sessions_has_more=len(stars or []) > 10,
               guidance={"next_best_query": "Read one session in full with recent_activity (start and end), or search_memory for an "
                                            "identifier or phrase you saw. A star marks an example the user chose: intent, not repetition."})
    order = ("time_range", "data_status", "total_moments", "total_active_minutes", "apps", "windows", "sessions", "key_texts",
             "audio_summary", "snippets", "starred_sessions", "starred_sessions_has_more", "guidance")
    return {k: out[k] for k in order if k in out}
