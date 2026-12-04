"""memory.sqlite: our own index of captured moments (moments, chunks, FTS5), with scope compiled into every query.

Moments carry Pensieve-style metadata columns (source, ts, app, window, url, domain, speaker) so the
scope compiler can express a grant as plain SQL predicates. Text is split into chunks of at most
CHUNK_CHARS characters; the chunk is the unit agents receive, which bounds every snippet.
Text is stored after ingest-time redaction, and excluded moments are never stored.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone

from .capture import Moment
from .db import Database, from_us, iso, to_us
from .policy import Exclusions, domain_of
from .scope import CompiledScope, exclusion_clause

CHUNK_CHARS = 600
BM25_WEIGHTS = (1.0, 0.35)  # text, then meta (app, window title, site)

SCHEMA = """
CREATE TABLE IF NOT EXISTS moments(
  id          INTEGER PRIMARY KEY,
  ref         TEXT NOT NULL UNIQUE,
  ts          INTEGER NOT NULL,              -- microseconds since the epoch, UTC
  source      TEXT NOT NULL CHECK (source IN ('screen','audio','input')),
  app         TEXT,
  app_lc      TEXT NOT NULL DEFAULT '',
  window      TEXT,
  window_lc   TEXT NOT NULL DEFAULT '',
  url         TEXT,
  domain      TEXT,
  speaker     TEXT,
  text_source TEXT,
  text        TEXT NOT NULL,
  ingested_at INTEGER NOT NULL,
  last_ts     INTEGER,                       -- last time a near-identical grab of this window was merged in
  merged      INTEGER NOT NULL DEFAULT 0     -- how many grabs were merged into this moment
);
CREATE INDEX IF NOT EXISTS moments_ts ON moments(ts);
CREATE TABLE IF NOT EXISTS merged_refs(ref TEXT PRIMARY KEY, moment_id INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS moments_source_ts ON moments(source, ts);
CREATE INDEX IF NOT EXISTS moments_app_ts ON moments(app_lc, ts);

CREATE TABLE IF NOT EXISTS chunks(
  id        INTEGER PRIMARY KEY,
  moment_id INTEGER NOT NULL REFERENCES moments(id) ON DELETE CASCADE,
  seq       INTEGER NOT NULL,
  text      TEXT NOT NULL,
  meta      TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS chunks_moment ON chunks(moment_id);

CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
  text, meta, content='chunks', content_rowid='id', tokenize='porter unicode61 remove_diacritics 2'
);
CREATE TRIGGER IF NOT EXISTS chunks_ai AFTER INSERT ON chunks BEGIN
  INSERT INTO chunks_fts(rowid, text, meta) VALUES (new.id, new.text, new.meta);
END;
CREATE TRIGGER IF NOT EXISTS chunks_ad AFTER DELETE ON chunks BEGIN
  INSERT INTO chunks_fts(chunks_fts, rowid, text, meta) VALUES ('delete', old.id, old.text, old.meta);
END;

CREATE TABLE IF NOT EXISTS chunk_vecs(
  chunk_id  INTEGER PRIMARY KEY REFERENCES chunks(id) ON DELETE CASCADE,
  model     TEXT NOT NULL,
  embedding BLOB NOT NULL                    -- float32 little-endian, read with sqlite-vec's vec_distance_cosine
);

CREATE TABLE IF NOT EXISTS cursors(
  content_type TEXT PRIMARY KEY,
  last_ts      INTEGER NOT NULL,
  updated_at   INTEGER NOT NULL,
  last_added   INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""

STOPWORDS = set(
    "a an and are as at be but by can could did do does for from had has have how i if in into is it its "
    "me my of on or our so than that the their them then there these this those to was we were what when "
    "where which who why will with you your about after before just any all again why's what's".split()
)
MAX_KEYWORDS = 6


def keywords(query: str) -> list[str]:
    words = [w for w in re.findall(r"[A-Za-z0-9_.:/-]{2,}", query.lower()) if w not in STOPWORDS]
    seen: list[str] = []
    for w in words:
        if w not in seen:
            seen.append(w)
    return seen[:MAX_KEYWORDS]


def fts_query(query: str) -> str | None:
    """OR of quoted keywords. Quoting stops FTS5 syntax in user or agent input from being interpreted."""
    kws = keywords(query)
    if not kws:
        kws = [w for w in re.findall(r"\w{2,}", query.lower())][:MAX_KEYWORDS]
    if not kws:
        return None
    return " OR ".join('"' + k.replace('"', '""') + '"' for k in kws)


def chunk_text(text: str, size: int = CHUNK_CHARS) -> list[str]:
    text = text.strip()
    if len(text) <= size:
        return [text] if text else []
    chunks, cur = [], ""
    for word in re.split(r"(\s+)", text):
        if len(cur) + len(word) > size and cur.strip():
            chunks.append(cur.strip())
            cur = ""
        while len(word) > size:  # a single very long token
            chunks.append(word[:size])
            word = word[size:]
        cur += word
    if cur.strip():
        chunks.append(cur.strip())
    return chunks


@dataclass(frozen=True)
class Stored:
    """A moment as stored in the index."""

    id: int
    moment: Moment
    domain: str | None


@dataclass(frozen=True)
class Hit:
    """One ranked chunk inside the scope."""

    stored: Stored
    chunk_id: int
    text: str
    score: float


def _row_to_stored(r) -> Stored:
    return Stored(
        id=r["id"],
        domain=r["domain"],
        moment=Moment(
            ref=r["ref"], ts=from_us(r["ts"]), source=r["source"], text=r["text"], app=r["app"],
            window=r["window"], url=r["url"], speaker=r["speaker"], text_source=r["text_source"],
        ),
    )


_MOMENT_COLS = "m.id, m.ref, m.ts, m.source, m.app, m.window, m.url, m.domain, m.speaker, m.text_source, m.text"


def _load_vec(conn) -> None:
    try:
        import sqlite_vec

        conn.enable_load_extension(True)
        sqlite_vec.load(conn)
        conn.enable_load_extension(False)
    except Exception:  # vector search is optional; keyword search keeps working
        pass


VECTOR_MAX_DISTANCE = 0.42  # cosine distance; above this a chunk is not considered related (tuned on bge-small)


MERGE_SPAN_US = 10 * 60 * 1_000_000  # a merged moment covers at most 10 minutes from its first grab
MAX_MERGED_CHARS = 60_000  # past this, a new grab starts a new moment
_TOKEN = re.compile(r"\w{2,}")


def _tokens(text: str) -> set[str]:
    return set(_TOKEN.findall(text.lower()))


def similarity(a: str, b: str) -> float:
    """Jaccard similarity of the two texts' word sets (1.0 = the same words)."""
    ta, tb = _tokens(a), _tokens(b)
    return len(ta & tb) / len(ta | tb) if (ta or tb) else 1.0


def new_lines(old: str, new: str) -> list[str]:
    """Lines of `new` that `old` does not have, in order, without repeats."""
    seen = {line.strip() for line in old.splitlines()}
    out: list[str] = []
    for line in new.splitlines():
        t = line.strip()
        if t and t not in seen:
            seen.add(t)
            out.append(t)
    return out


class MemoryIndex:
    def __init__(self, path):
        self.db = Database(path, SCHEMA, on_connect=_load_vec)
        cols = {r[1] for r in self.db.conn().execute("PRAGMA table_info(moments)")}
        if "last_ts" not in cols:  # indexes created before merging existed
            self.db.conn().execute("ALTER TABLE moments ADD COLUMN last_ts INTEGER")
            self.db.conn().execute("ALTER TABLE moments ADD COLUMN merged INTEGER NOT NULL DEFAULT 0")
        self.db.conn().execute("CREATE INDEX IF NOT EXISTS moments_window_ts ON moments(source, app_lc, window_lc, ts)")

    def _append_lines(self, c, mid: int, text: str, lines: list[str], meta: str) -> str:
        """Append new lines to a stored moment as extra chunks (indexed and embedded like any chunk)."""
        if not lines:
            return text
        extra = "\n".join(lines)
        seq = c.execute("SELECT coalesce(max(seq), -1) + 1 FROM chunks WHERE moment_id = ?", (mid,)).fetchone()[0]
        for i, piece in enumerate(chunk_text(extra)):
            c.execute("INSERT INTO chunks(moment_id, seq, text, meta) VALUES (?,?,?,?)", (mid, seq + i, piece, meta))
        text = text + "\n" + extra
        c.execute("UPDATE moments SET text = ? WHERE id = ?", (text, mid))
        return text

    # ------------------------------------------------------------------ writes
    def add(self, moments: list[Moment], now: datetime | None = None, merge_similarity: float | None = None) -> tuple[int, int, int]:
        """Insert moments (already redacted and exclusion-checked). Returns (added, duplicates, merged).

        With `merge_similarity`, a screen or input moment whose words overlap at least that much (Jaccard) with the
        latest moment of the same app and window from the previous 10 minutes is merged into it: only its new lines
        are appended, and the span (last_ts) is extended. Its ref is remembered, so re-reads stay duplicates.
        """
        now_us = to_us(now or datetime.now(timezone.utc))
        added = dup = merged = 0
        with self.db.tx() as c:
            for m in moments:
                if not m.text.strip():
                    continue
                if c.execute("SELECT 1 FROM moments WHERE ref = ? UNION ALL SELECT 1 FROM merged_refs WHERE ref = ? LIMIT 1", (m.ref, m.ref)).fetchone():
                    dup += 1
                    continue
                ts, app_lc, win_lc = to_us(m.ts), (m.app or "").lower(), (m.window or "").lower()
                meta = " ".join(v for v in (m.app, m.window, domain_of(m.url), m.speaker) if v)
                if merge_similarity is not None and m.source in ("screen", "input"):
                    prev = c.execute(
                        "SELECT id, text, coalesce(last_ts, ts) FROM moments WHERE source = ? AND app_lc = ? AND window_lc = ? "
                        "AND ts BETWEEN ? AND ? ORDER BY ts DESC LIMIT 1",
                        (m.source, app_lc, win_lc, ts - MERGE_SPAN_US, ts)).fetchone()
                    if prev is not None and similarity(prev[1], m.text) >= merge_similarity:
                        lines = new_lines(prev[1], m.text)
                        if len(prev[1]) + sum(len(x) + 1 for x in lines) <= MAX_MERGED_CHARS:
                            self._append_lines(c, prev[0], prev[1], lines, meta)
                            c.execute("UPDATE moments SET last_ts = ?, merged = merged + 1 WHERE id = ?", (max(prev[2], ts), prev[0]))
                            c.execute("INSERT OR IGNORE INTO merged_refs(ref, moment_id) VALUES (?, ?)", (m.ref, prev[0]))
                            merged += 1
                            continue
                cur = c.execute(
                    "INSERT INTO moments(ref, ts, source, app, app_lc, window, window_lc, url, domain, speaker, text_source, text, ingested_at)"
                    " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (m.ref, ts, m.source, m.app, app_lc, m.window, win_lc, m.url, domain_of(m.url), m.speaker, m.text_source, m.text, now_us),
                )
                mid = cur.lastrowid
                for i, piece in enumerate(chunk_text(m.text)):
                    c.execute("INSERT INTO chunks(moment_id, seq, text, meta) VALUES (?,?,?,?)", (mid, i, piece, meta))
                added += 1
        return added, dup, merged

    def compact(self, merge_similarity: float = 0.9) -> dict:
        """Merge near-duplicate moments that are already stored (same rule as at ingest). Returns counts."""
        from .capture import clean_name

        before_m = self.db.conn().execute("SELECT count(*) FROM moments").fetchone()[0]
        before_c = self.db.conn().execute("SELECT count(*) FROM chunks").fetchone()[0]
        removed = 0
        with self.db.tx(immediate=True) as c:
            for mid, app, window in c.execute("SELECT id, app, window FROM moments").fetchall():  # names stored before cleaning
                ca, cw = clean_name(app), clean_name(window)
                if (ca, cw) != (app, window):
                    c.execute("UPDATE moments SET app = ?, app_lc = ?, window = ?, window_lc = ? WHERE id = ?",
                              (ca, (ca or "").lower(), cw, (cw or "").lower(), mid))
            rows = c.execute("SELECT id, ts, source, app_lc, window_lc, app, window, url, speaker, text, coalesce(last_ts, ts), merged "
                             "FROM moments WHERE source IN ('screen','input') ORDER BY source, app_lc, window_lc, ts").fetchall()
            anchor = None  # [id, ts, key, text, last_ts, meta]
            for r in rows:
                key = (r[2], r[3], r[4])
                meta = " ".join(v for v in (r[5], r[6], domain_of(r[7]), r[8]) if v)
                if (anchor is not None and anchor[2] == key and r[1] - anchor[1] <= MERGE_SPAN_US
                        and similarity(anchor[3], r[9]) >= merge_similarity):
                    lines = new_lines(anchor[3], r[9])
                    if len(anchor[3]) + sum(len(x) + 1 for x in lines) <= MAX_MERGED_CHARS:
                        anchor[3] = self._append_lines(c, anchor[0], anchor[3], lines, anchor[5])
                        anchor[4] = max(anchor[4], r[10])
                        c.execute("UPDATE moments SET last_ts = ?, merged = merged + ? WHERE id = ?", (anchor[4], 1 + r[11], anchor[0]))
                        ref = c.execute("SELECT ref FROM moments WHERE id = ?", (r[0],)).fetchone()[0]
                        c.execute("UPDATE merged_refs SET moment_id = ? WHERE moment_id = ?", (anchor[0], r[0]))
                        c.execute("INSERT OR IGNORE INTO merged_refs(ref, moment_id) VALUES (?, ?)", (ref, anchor[0]))
                        self._delete_ids(c, [r[0]], keep_refs=True)
                        removed += 1
                        continue
                anchor = [r[0], r[1], key, r[9], r[10], meta]
        after_c = self.db.conn().execute("SELECT count(*) FROM chunks").fetchone()[0]
        return {"moments_before": before_m, "moments_after": before_m - removed, "merged": removed,
                "chunks_before": before_c, "chunks_after": after_c}

    def purge_excluded(self, ex: Exclusions) -> int:
        """Delete stored moments that match the exclusions (run when the exclusion rules change)."""
        clause = exclusion_clause(ex)
        if clause is None:
            return 0
        with self.db.tx() as c:
            ids = [r[0] for r in c.execute(f"SELECT m.id FROM moments m WHERE NOT ({clause.sql})", clause.params)]
            self._delete_ids(c, ids)
        return len(ids)

    def _delete_ids(self, c, ids: list[int], keep_refs: bool = False) -> None:
        for i in range(0, len(ids), 500):
            part = ids[i: i + 500]
            qs = ",".join("?" * len(part))
            if not keep_refs:
                c.execute(f"DELETE FROM merged_refs WHERE moment_id IN ({qs})", part)
            c.execute(f"DELETE FROM chunk_vecs WHERE chunk_id IN (SELECT id FROM chunks WHERE moment_id IN ({qs}))", part)
            c.execute(f"DELETE FROM chunks WHERE moment_id IN ({qs})", part)
            c.execute(f"DELETE FROM moments WHERE id IN ({qs})", part)

    def delete_range(self, start: datetime, end: datetime) -> dict:
        """Delete every moment in [start, end] (with its chunks and vectors) and remember the range as forgotten,
        so ingest never brings it back even if the capture service still holds a copy."""
        with self.db.tx(immediate=True) as c:
            rows = c.execute("SELECT id, source FROM moments WHERE ts <= ? AND coalesce(last_ts, ts) >= ?",
                             (to_us(end), to_us(start))).fetchall()  # any moment whose span overlaps the range
            self._delete_ids(c, [r[0] for r in rows])
            ranges = self.forgotten()
            ranges.append((to_us(start), to_us(end)))
            c.execute("INSERT INTO meta(key, value) VALUES ('forgotten', ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                      (json.dumps(sorted(ranges)),))
        return {"moments": len(rows), "by_source": dict(Counter(r[1] for r in rows))}

    def forgotten(self) -> list[tuple[int, int]]:
        raw = self.get_meta("forgotten")
        return [tuple(x) for x in json.loads(raw)] if raw else []

    def is_forgotten(self, ts: datetime, ranges: list[tuple[int, int]] | None = None) -> bool:
        t = to_us(ts)
        return any(a <= t <= b for a, b in (ranges if ranges is not None else self.forgotten()))

    def apply_retention(self, days: int | None, now: datetime) -> int:
        if not days:
            return 0
        cutoff = to_us(now) - days * 86_400_000_000
        with self.db.tx(immediate=True) as c:
            ids = [r[0] for r in c.execute("SELECT id FROM moments WHERE ts < ?", (cutoff,))]
            self._delete_ids(c, ids)
        return len(ids)

    def sync_exclusions(self, ex: Exclusions) -> int:
        """Purge once per change of the exclusion rules. Returns how many stored moments were removed."""
        digest = ex.sha256()
        if self.get_meta("exclusions_sha256") == digest:
            return 0
        n = self.purge_excluded(ex)
        self.set_meta("exclusions_sha256", digest)
        return n

    def get_meta(self, key: str) -> str | None:
        r = self.db.conn().execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return r[0] if r else None

    def set_meta(self, key: str, value: str) -> None:
        self.db.conn().execute("INSERT INTO meta(key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, value))

    def cursor(self, content_type: str) -> datetime | None:
        r = self.db.conn().execute("SELECT last_ts FROM cursors WHERE content_type = ?", (content_type,)).fetchone()
        return from_us(r[0]) if r else None

    def set_cursor(self, content_type: str, last: datetime, now: datetime, added: int) -> None:
        self.db.conn().execute(
            "INSERT INTO cursors(content_type, last_ts, updated_at, last_added) VALUES (?,?,?,?) "
            "ON CONFLICT(content_type) DO UPDATE SET last_ts = excluded.last_ts, updated_at = excluded.updated_at, last_added = excluded.last_added",
            (content_type, to_us(last), to_us(now), added),
        )

    # ------------------------------------------------------------------ scoped reads (agents, lens)
    def scoped_search(self, scope: CompiledScope, fts: str | None, limit: int) -> list[Hit]:
        """Best chunks inside the scope. The scope is part of the WHERE clause, so it applies before ranking and LIMIT."""
        c = self.db.conn()
        if fts:
            sql = (
                f"SELECT c.id AS chunk_id, c.text AS chunk_text, bm25(chunks_fts, {BM25_WEIGHTS[0]}, {BM25_WEIGHTS[1]}) AS score, {_MOMENT_COLS} "
                "FROM chunks_fts JOIN chunks c ON c.id = chunks_fts.rowid JOIN moments m ON m.id = c.moment_id "
                f"WHERE chunks_fts MATCH ? AND {scope.where} ORDER BY score, m.ts DESC LIMIT ?"
            )
            rows = c.execute(sql, [fts, *scope.params, limit]).fetchall()
        else:  # no usable keywords: most recent moments in scope
            sql = (
                f"SELECT c.id AS chunk_id, c.text AS chunk_text, 0.0 AS score, {_MOMENT_COLS} "
                "FROM moments m JOIN chunks c ON c.moment_id = m.id AND c.seq = 0 "
                f"WHERE {scope.where} ORDER BY m.ts DESC LIMIT ?"
            )
            rows = c.execute(sql, [*scope.params, limit]).fetchall()
        return [Hit(_row_to_stored(r), r["chunk_id"], r["chunk_text"], r["score"]) for r in rows]

    # ------------------------------------------------------------------ vectors
    def embed_pending(self, embedder, batch: int = 64, max_batches: int = 1000) -> int:
        """Embed chunks that have no vector for this embedder's model yet. Returns how many were embedded."""
        from .embed import pack

        done = 0
        for _ in range(max_batches):
            rows = self.db.conn().execute(
                "SELECT c.id, c.text FROM chunks c LEFT JOIN chunk_vecs v ON v.chunk_id = c.id AND v.model = ? "
                "WHERE v.chunk_id IS NULL ORDER BY c.id LIMIT ?", (embedder.model, batch)).fetchall()
            if not rows:
                break
            vecs = embedder.embed_passages([r[1] for r in rows])
            with self.db.tx() as c:
                c.executemany("INSERT OR REPLACE INTO chunk_vecs(chunk_id, model, embedding) VALUES (?,?,?)",
                              [(r[0], embedder.model, pack(v)) for r, v in zip(rows, vecs)])
            done += len(rows)
        return done

    def vector_search(self, scope: CompiledScope, qvec, model: str, limit: int, max_distance: float = VECTOR_MAX_DISTANCE) -> list[Hit]:
        """Nearest chunks inside the scope, by cosine distance. The scope is in the WHERE clause, so it applies before
        ranking, exactly as for keyword search. An exact scan over in-scope chunks (fast enough for one person's memory)."""
        from .embed import pack

        sql = (
            f"SELECT c.id AS chunk_id, c.text AS chunk_text, vec_distance_cosine(v.embedding, ?) AS score, {_MOMENT_COLS} "
            "FROM chunk_vecs v JOIN chunks c ON c.id = v.chunk_id JOIN moments m ON m.id = c.moment_id "
            f"WHERE v.model = ? AND {scope.where} AND vec_distance_cosine(v.embedding, ?) <= ? ORDER BY score, m.ts DESC LIMIT ?"
        )
        q = pack(qvec)
        rows = self.db.conn().execute(sql, [q, model, *scope.params, q, max_distance, limit]).fetchall()
        return [Hit(_row_to_stored(r), r["chunk_id"], r["chunk_text"], r["score"]) for r in rows]

    def vector_count(self, model: str) -> int:
        return self.db.conn().execute("SELECT count(*) FROM chunk_vecs WHERE model = ?", (model,)).fetchone()[0]

    def withheld(self, scope: CompiledScope, fts: str) -> Counter:
        """For the owner's receipt only: how many *matching* moments were outside the scope, by first failed rule.

        This is an audit count. Agents never see it; they get one fixed note when it is non-zero.
        """
        case_sql, case_params = scope.reason_case()
        sql = (
            "SELECT reason, count(*) FROM ("
            f"  SELECT DISTINCT m.id, {case_sql} AS reason "
            "  FROM chunks_fts JOIN chunks c ON c.id = chunks_fts.rowid JOIN moments m ON m.id = c.moment_id "
            "  WHERE chunks_fts MATCH ?"
            ") WHERE reason IS NOT NULL GROUP BY reason"
        )
        return Counter({r[0]: r[1] for r in self.db.conn().execute(sql, [*case_params, fts])})

    def moments_in(self, scope: CompiledScope | None = None, start: datetime | None = None, end: datetime | None = None,
                   limit: int = 20000) -> list[Moment]:
        """Whole moments, oldest first: inside an agent's compiled scope, or (scope None) the owner's own range."""
        if scope is not None:
            where, params = scope.where, list(scope.params)
        else:
            where, params = "m.ts BETWEEN ? AND ?", [to_us(start or datetime(1970, 1, 1, tzinfo=timezone.utc)), to_us(end or datetime.now(timezone.utc))]
        rows = self.db.conn().execute(f"SELECT {_MOMENT_COLS} FROM moments m WHERE {where} ORDER BY m.ts LIMIT ?", [*params, limit]).fetchall()
        return [_row_to_stored(r).moment for r in rows]

    def moments_by_refs(self, refs) -> dict[str, Moment]:
        """Whole moments by ref, following merges (a merged grab's ref resolves to the moment it was merged into)."""
        refs = [r for r in set(refs) if r]
        out: dict[str, Moment] = {}
        conn = self.db.conn()
        for i in range(0, len(refs), 500):
            part = refs[i:i + 500]
            qs = ",".join("?" * len(part))
            for r in conn.execute(f"SELECT {_MOMENT_COLS} FROM moments m WHERE m.ref IN ({qs})", part):
                out[r["ref"]] = _row_to_stored(r).moment
            for r in conn.execute(f"SELECT mr.ref AS alias, {_MOMENT_COLS} FROM merged_refs mr JOIN moments m ON m.id = mr.moment_id "
                                  f"WHERE mr.ref IN ({qs})", part):
                out.setdefault(r["alias"], _row_to_stored(r).moment)
        return out

    def scope_ids(self, scope: CompiledScope) -> set[int]:
        return {r[0] for r in self.db.conn().execute(f"SELECT m.id FROM moments m WHERE {scope.where}", scope.params)}

    def classify(self, scope: CompiledScope, start: datetime, end: datetime, limit: int = 5000) -> list[dict]:
        """Every stored moment in [start, end] with visible/hidden and the first failed rule (the lens overlay)."""
        case_sql, case_params = scope.reason_case()
        rows = self.db.conn().execute(
            f"SELECT m.id, {case_sql} AS reason FROM moments m WHERE m.ts BETWEEN ? AND ? ORDER BY m.ts LIMIT ?",
            [*case_params, to_us(start), to_us(end), limit],
        )
        return [{"id": r[0], "visible": r[1] is None, "reason": r[1]} for r in rows]

    # ------------------------------------------------------------------ owner reads (console)
    def owner_search(self, q: str | None, *, source: str | None = None, app: str | None = None,
                     start: datetime | None = None, end: datetime | None = None, limit: int = 50, offset: int = 0) -> tuple[int, list[Stored]]:
        where, params = [], []
        if source:
            where.append("m.source = ?")
            params.append(source)
        if app:
            where.append("m.app_lc = ?")
            params.append(app.lower())
        if start:
            where.append("m.ts >= ?")
            params.append(to_us(start))
        if end:
            where.append("m.ts <= ?")
            params.append(to_us(end))
        c = self.db.conn()
        fts = fts_query(q) if q else None
        cond = (" AND " + " AND ".join(where)) if where else ""
        if fts:
            # bm25() cannot sit inside an aggregate, so rank chunks in a materialised CTE first, then keep each moment's best chunk.
            base = (
                "WITH hits AS MATERIALIZED (SELECT c.moment_id AS mid, "
                f"bm25(chunks_fts, {BM25_WEIGHTS[0]}, {BM25_WEIGHTS[1]}) AS score "
                "FROM chunks_fts JOIN chunks c ON c.id = chunks_fts.rowid WHERE chunks_fts MATCH ?), "
                "best AS (SELECT mid, min(score) AS score FROM hits GROUP BY mid) "
                "SELECT {cols} FROM moments m JOIN best h ON h.mid = m.id "
                f"WHERE 1{cond}"
            )
            total = c.execute(base.format(cols="count(*)"), [fts, *params]).fetchone()[0]
            rows = c.execute(base.format(cols=_MOMENT_COLS) + " ORDER BY h.score, m.ts DESC LIMIT ? OFFSET ?", [fts, *params, limit, offset]).fetchall()
        else:
            base = f"FROM moments m WHERE 1{cond}"
            total = c.execute(f"SELECT count(*) {base}", params).fetchone()[0]
            rows = c.execute(f"SELECT {_MOMENT_COLS} {base} ORDER BY m.ts DESC LIMIT ? OFFSET ?", [*params, limit, offset]).fetchall()
        return total, [_row_to_stored(r) for r in rows]

    def stats(self) -> dict:
        c = self.db.conn()
        by_source = {r[0]: r[1] for r in c.execute("SELECT source, count(*) FROM moments GROUP BY source")}
        first, last = c.execute("SELECT min(ts), max(ts) FROM moments").fetchone()
        cursors = {r[0]: {"last": iso(from_us(r[1])), "updated": iso(from_us(r[2])), "last_added": r[3]}
                   for r in c.execute("SELECT content_type, last_ts, updated_at, last_added FROM cursors")}
        last_ingest = max((v["updated"] for v in cursors.values()), default=None)
        return {
            "moments": sum(by_source.values()),
            "by_source": by_source,
            "first": iso(from_us(first)) if first is not None else None,
            "last": iso(from_us(last)) if last is not None else None,
            "last_ingest": last_ingest,
            "cursors": cursors,
            "excluded_total": int(self.get_meta("excluded_total") or 0),
            "merged_total": c.execute("SELECT coalesce(sum(merged), 0) FROM moments").fetchone()[0],
        }

    def add_excluded(self, n: int) -> None:
        if n:
            self.set_meta("excluded_total", str(int(self.get_meta("excluded_total") or 0) + n))

    def raw_dump(self) -> str:
        """Everything stored, as SQL text (tests use it to prove what never reached the index)."""
        return "\n".join(self.db.conn().iterdump())
