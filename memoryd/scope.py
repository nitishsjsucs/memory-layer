"""The scope compiler: turns a grant (plus the time window and the global exclusions) into a SQL WHERE clause.

This is the Phase 1 change the evaluation is about. In Phase 0 the gate asked the capture service for
matches and then threw away the ones outside the grant (post-filtering), so out-of-scope moments took
part in ranking and could crowd in-scope ones off the page. Here the grant is compiled into the
retrieval query itself: out-of-scope rows never reach ranking or LIMIT.

Every rule becomes one clause with a reason. The WHERE clause is the AND of all clauses; for the owner's
receipt and the lens, a CASE expression names the first clause a hidden moment fails, in the same order
as the Python oracle `in_scope()`. Clauses never evaluate to NULL (nullable columns are wrapped in
coalesce), so NOT(clause) is always a proper boolean.

Columns (alias m = moments): source, ts (microseconds, UTC), app_lc, window_lc (lower-case, never NULL),
url (NULL when the moment has none), domain (lower-case host without www., NULL if unparseable).
"""

from __future__ import annotations

import fnmatch
from dataclasses import dataclass
from datetime import datetime

from .capture import Moment
from .db import to_us
from .policy import Exclusions, Grant, domain_matches, domain_of

VISUAL = "m.source IN ('screen','input')"  # app, site and window rules apply to screen and input moments


@dataclass(frozen=True)
class Clause:
    reason: str
    sql: str
    params: tuple = ()


@dataclass(frozen=True)
class CompiledScope:
    clauses: tuple[Clause, ...]
    start: datetime
    end: datetime

    @property
    def where(self) -> str:
        return " AND ".join(f"({c.sql})" for c in self.clauses) or "1"

    @property
    def params(self) -> list:
        return [p for c in self.clauses for p in c.params]

    def reason_case(self) -> tuple[str, list]:
        """SQL expression naming the first failed rule (NULL when the moment is in scope), and its params."""
        if not self.clauses:
            return "NULL", []
        whens = " ".join(f"WHEN NOT ({c.sql}) THEN '{c.reason}'" for c in self.clauses)
        return f"CASE {whens} ELSE NULL END", self.params


def _qs(n: int) -> str:
    return ",".join("?" * n)


def _domain_sql(domains: list[str]) -> tuple[str, tuple]:
    if not domains:
        return "0", ()
    parts, params = [], []
    for d in domains:
        parts.append("m.domain = ? OR m.domain GLOB ?")
        params += [d, "*." + d]
    return " OR ".join(parts), tuple(params)


def exclusion_clause(ex: Exclusions) -> Clause | None:
    if ex.empty:
        return None
    parts, params = [], []
    if ex.apps:
        apps = sorted(ex.apps)
        parts.append(f"m.app_lc IN ({_qs(len(apps))})")
        params += apps
    for g in ex.window_globs:
        parts.append("m.window_lc GLOB ?")
        params.append(g)
    if ex.url_domains:
        sql, p = _domain_sql(sorted(ex.url_domains))
        parts.append(f"(m.url IS NOT NULL AND coalesce(({sql}), 0))")
        params += p
    return Clause("excluded", f"NOT coalesce(({' OR '.join(parts)}), 0)", tuple(params))


def compile_scope(g: Grant, start: datetime, end: datetime, exclusions: Exclusions | None = None) -> CompiledScope:
    clauses: list[Clause] = []
    ex = exclusion_clause(exclusions) if exclusions else None
    if ex:
        clauses.append(ex)
    sources = sorted(g.sources)
    clauses.append(Clause("source_not_allowed", f"m.source IN ({_qs(len(sources))})", tuple(sources)))
    clauses.append(Clause("outside_time_window", "m.ts BETWEEN ? AND ?", (to_us(start), to_us(end))))
    if g.allow_apps is not None:
        apps = sorted({a.lower() for a in g.allow_apps})
        inner = f"m.app_lc IN ({_qs(len(apps))})" if apps else "0"
        clauses.append(Clause("app_not_allowed", f"NOT {VISUAL} OR {inner}", tuple(apps)))
    if g.allow_url_domains is not None:
        sql, params = _domain_sql(sorted(g.allow_url_domains))
        clauses.append(Clause("site_not_allowed", f"NOT {VISUAL} OR m.url IS NULL OR coalesce(({sql}), 0)", params))
    if g.deny_window_globs:
        ors = " OR ".join("m.window_lc GLOB ?" for _ in g.deny_window_globs)
        clauses.append(Clause("window_denied", f"NOT {VISUAL} OR NOT ({ors})", tuple(g.deny_window_globs)))
    return CompiledScope(tuple(clauses), start, end)


def in_scope(m: Moment, g: Grant, start: datetime, end: datetime, exclusions: Exclusions | None = None) -> tuple[bool, str]:
    """The Python oracle: the same rules, one moment at a time. Phase 0 post-filters with it; tests check the SQL against it."""
    if exclusions is not None and not exclusions.empty and exclusions.matches(m.app, m.window, m.url):
        return False, "excluded"
    if m.source not in g.sources:
        return False, "source_not_allowed"
    if not (start <= m.ts <= end):
        return False, "outside_time_window"
    if m.source in ("screen", "input"):
        if g.allow_apps is not None and (m.app or "").lower() not in {a.lower() for a in g.allow_apps}:
            return False, "app_not_allowed"
        if g.allow_url_domains is not None and m.url is not None:
            d = domain_of(m.url)
            if d is None or not domain_matches(d, g.allow_url_domains):
                return False, "site_not_allowed"
        title = (m.window or "").lower()
        if any(fnmatch.fnmatchcase(title, pat) for pat in g.deny_window_globs):
            return False, "window_denied"
    return True, ""
