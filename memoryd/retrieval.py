"""Retrievers: where the gate gets candidate moments from.

- IndexRetriever (Phase 1, default): our own memory.sqlite. The grant is compiled into the SQL WHERE clause,
  so out-of-scope moments never take part in ranking or LIMIT.
- CapturePostFilter (Phase 0, kept as the evaluation's post-filter baseline): asks the capture service's
  search API, then drops what falls outside the grant. Out-of-scope matches can crowd in-scope ones off
  the page; pushing one allowed app per query into the API softens that but does not remove it.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime

from .capture import CaptureClient, CaptureError, Moment
from .index import MemoryIndex, fts_query, keywords
from .policy import Exclusions, Grant
from .scope import compile_scope, in_scope

MAX_APP_PUSHDOWN = 8


@dataclass(frozen=True)
class Candidate:
    moment: Moment
    text: str  # what may be released: the best chunk (index) or the moment text (capture)
    score: float
    moment_id: int | None = None


@dataclass
class Retrieved:
    hits: list[Candidate]  # in scope, best first, one per moment
    withheld: Counter = field(default_factory=Counter)  # matches outside the scope, by first failed rule (owner-facing)
    mode: str = ""
    withheld_capped: bool = False  # the index stopped counting at its cap: the withheld count means "at least"


class RetrievalError(RuntimeError):
    def __init__(self, reason: str, detail: str):
        super().__init__(detail)
        self.reason = reason


RRF_K = 60  # reciprocal-rank fusion constant


class IndexRetriever:
    """Keyword (FTS5) search, plus vector search when an embedder is given, fused by reciprocal rank.

    Both rankings run with the grant in their WHERE clause, so out-of-scope moments never take part in either one.
    """

    def __init__(self, index: MemoryIndex, embedder=None, max_distance: float | None = None):
        self.index = index
        self.embedder = embedder
        self.max_distance = max_distance

    @property
    def mode(self) -> str:
        return "index_hybrid" if self.embedder is not None else "index"

    def retrieve(self, g: Grant, query: str, start: datetime, end: datetime, exclusions: Exclusions | None, want: int) -> Retrieved:
        import sqlite3

        from .index import VECTOR_MAX_DISTANCE

        scope = compile_scope(g, start, end, exclusions)
        fts = fts_query(query)
        pool = want * 4 + 10
        try:
            kw = self.index.scoped_search(scope, fts, limit=pool) if fts else []
            vec = []
            if self.embedder is not None and query.strip():
                try:
                    qv = self.embedder.embed_query(query)
                    vec = self.index.vector_search(scope, qv, self.embedder.model, pool, self.max_distance or VECTOR_MAX_DISTANCE)
                except sqlite3.Error:
                    raise
                except Exception:  # the model failed at query time: keyword results still stand
                    vec = []
            if not kw and not vec and not fts:
                kw = self.index.scoped_search(scope, None, limit=pool)  # no usable words: most recent in scope
            withheld = self.index.withheld(scope, fts) if fts else Counter()  # within the time window, capped
        except sqlite3.Error as e:
            raise RetrievalError("memory_unavailable", f"index error: {e}") from e

        scores: dict[int, float] = {}
        best: dict[int, object] = {}
        for hits in (kw, vec):
            seen: set[int] = set()
            rank = 0
            for h in hits:
                mid = h.stored.id
                if mid in seen:
                    continue
                seen.add(mid)
                rank += 1
                scores[mid] = scores.get(mid, 0.0) + 1.0 / (RRF_K + rank)
                best.setdefault(mid, h)
        order = sorted(scores, key=lambda m: (-scores[m], -best[m].stored.moment.ts.timestamp()))
        out = [Candidate(best[m].stored.moment, best[m].text, scores[m], m) for m in order[:want]]
        return Retrieved(out, withheld, self.mode, bool(getattr(withheld, "capped", False)))


class CapturePostFilter:
    mode = "capture_postfilter"

    def __init__(self, capture: CaptureClient):
        self.capture = capture

    def _candidates(self, g: Grant, query: str, start: datetime, end: datetime, exclusions, want: int) -> tuple[list[Moment], Counter]:
        """One search per keyword; if that leaves the budget unfilled, push down each allowed app."""
        kws = keywords(query) or [query.strip()]
        content_type = "audio" if g.sources == {"audio"} else "all"
        per_call = max(20, want * 4)
        hits: dict[str, Moment] = {}
        score: Counter = Counter()

        def collect(app: str | None) -> None:
            for kw in kws:
                for m in self.capture.search(kw, content_type=content_type, start=start, end=end, app_name=app, limit=per_call):
                    if app is None or m.ref not in hits:
                        score[m.ref] += 1
                    hits[m.ref] = m

        collect(None)
        in_scope_now = sum(1 for m in hits.values() if in_scope(m, g, start, end, exclusions)[0])
        if in_scope_now < want and g.allow_apps is not None and len(g.allow_apps) <= MAX_APP_PUSHDOWN and g.sources <= {"screen", "input"}:
            for app in sorted(g.allow_apps):
                collect(app)
        return list(hits.values()), score

    def retrieve(self, g: Grant, query: str, start: datetime, end: datetime, exclusions: Exclusions | None, want: int) -> Retrieved:
        try:
            candidates, score = self._candidates(g, query, start, end, exclusions, want)
        except CaptureError as e:
            raise RetrievalError("capture_unavailable", str(e)) from e
        allowed: list[Moment] = []
        withheld: Counter = Counter()
        for m in candidates:
            ok, why = in_scope(m, g, start, end, exclusions)
            if ok:
                allowed.append(m)
            else:
                withheld[why] += 1
        allowed.sort(key=lambda m: (score[m.ref], m.ts), reverse=True)
        return Retrieved([Candidate(m, m.text, float(score[m.ref])) for m in allowed[:want]], withheld, self.mode)
