"""memory.sqlite: our own index of captured moments (moments, chunks, FTS5), with scope compiled into every query.

Moments carry Pensieve-style metadata columns (source, ts, app, window, url, domain, speaker) so the
scope compiler can express a grant as plain SQL predicates. Text is split into chunks of at most
CHUNK_CHARS characters; the chunk is the unit agents receive, which bounds every snippet.
Text, window titles, URLs and speaker names are stored after ingest-time redaction, and excluded moments are never
stored.

Forget is true down to the bytes. Deleted rows are zeroed in place (`PRAGMA secure_delete`), the full-text index removes
a deleted chunk's terms from its pages at once (FTS5 `secure-delete`) instead of leaving them until a merge, and
`scrub()` truncates the WAL, which still holds the page versions from before the delete. Every deletion path (Forget,
retention, an exclusion purge) ends with a scrub; `upgrade()` brings an index written by an older memoryd to the same
state once (masks its old rows, rebuilds the full-text index, VACUUMs away free pages).
"""

from __future__ import annotations

import json
import re
import sqlite3
import time
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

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
CREATE TABLE IF NOT EXISTS counters(key TEXT PRIMARY KEY, n INTEGER NOT NULL);
"""

# Kept by triggers so the status the console polls every few seconds reads a handful of rows instead of scanning
# every moment. Created after the column upgrades in MemoryIndex.__init__, because they name `merged`.
COUNTER_TRIGGERS = """
CREATE TRIGGER IF NOT EXISTS moments_count_ai AFTER INSERT ON moments BEGIN
  UPDATE counters SET n = n + 1 WHERE key = 'moments:' || new.source;
END;
CREATE TRIGGER IF NOT EXISTS moments_count_ai_merged AFTER INSERT ON moments WHEN new.merged <> 0 BEGIN
  UPDATE counters SET n = n + new.merged WHERE key = 'merged';
END;
CREATE TRIGGER IF NOT EXISTS moments_count_ad AFTER DELETE ON moments BEGIN
  UPDATE counters SET n = n - 1 WHERE key = 'moments:' || old.source;
  UPDATE counters SET n = n - old.merged WHERE key = 'merged' AND old.merged <> 0;
END;
CREATE TRIGGER IF NOT EXISTS moments_count_au AFTER UPDATE OF merged ON moments WHEN new.merged <> old.merged BEGIN
  UPDATE counters SET n = n + new.merged - old.merged WHERE key = 'merged';
END;
"""
SOURCES = ("screen", "audio", "input")

# 2: window titles, URLs and speakers masked at ingest; full-text secure-delete; the file scrubbed once.
STORAGE_VERSION = 2
WINDOW_LIMIT = 20000  # most moments one window read returns (the newest are kept)
CLASSIFY_LIMIT = 5000  # most moments the lens classifies (the newest are kept)
WITHHELD_CAP = 1000  # the receipt's withheld count stops here and says "at least"
# FTS5 secure-delete rewrites the pages of every term of a deleted chunk: about 1 ms per moment at 100k moments. Past
# this many chunks one merge of the whole full-text index is cheaper (about 0.3 s at 100k), so a big retention or
# exclusion purge does not hold the write lock for minutes. Both leave no deleted term in any page.
FTS_SECURE_MAX_CHUNKS = 1000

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


@dataclass(frozen=True)
class Window:
    """A bounded read of a time window, oldest first.

    When the window holds more than the limit, `truncated` is set and one end is left out: with kept="newest" (the
    default) nothing before `cutoff` was read; with kept="oldest" (a forward page from the window's start) nothing
    after it. A caller that reports on the read (a receipt, the lens) should say so.
    """

    items: list
    truncated: bool
    kept: str = "newest"
    cutoff: datetime | None = None

    @property
    def moments(self) -> list[Moment]:
        return self.items


class Withheld(Counter):
    """Matches outside the scope, by first failed rule. `capped`: counting stopped at the cap, so it is "at least"."""

    capped: bool = False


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


def label(app: str | None, window: str | None, url: str | None, speaker: str | None) -> str:
    """A chunk's label (the `meta` column, in the full-text index): its moment's app, window title, site and speaker.
    Every chunk of a moment carries its moment's label, whoever wrote it (ingest, a merge, compact, the upgrade)."""
    return " ".join(v for v in (app, window, domain_of(url), speaker) if v)


def _relabel(c, mid: int, meta: str) -> int:
    """Give every chunk of moment `mid` the label `meta`, keeping the full-text index in step (it has no update trigger:
    the old label's terms are deleted from it, which secure-delete removes from its pages). Returns chunks changed."""
    rows = c.execute("SELECT id, text, meta FROM chunks WHERE moment_id = ? AND meta <> ?", (mid, meta)).fetchall()
    for cid, text, old in rows:
        c.execute("INSERT INTO chunks_fts(chunks_fts, rowid, text, meta) VALUES ('delete', ?, ?, ?)", (cid, text, old))
        c.execute("UPDATE chunks SET meta = ? WHERE id = ?", (meta, cid))
        c.execute("INSERT INTO chunks_fts(rowid, text, meta) VALUES (?, ?, ?)", (cid, text, meta))
    return len(rows)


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
        fresh = str(path) == ":memory:" or not Path(path).exists() or Path(path).stat().st_size == 0
        self.db = Database(path, SCHEMA, on_connect=_load_vec, secure_delete=True)
        if fresh:  # written by this version from the first byte: nothing to upgrade
            self.set_meta("storage_version", str(STORAGE_VERSION))
        cols = {r[1] for r in self.db.conn().execute("PRAGMA table_info(moments)")}
        if "last_ts" not in cols:  # indexes created before merging existed
            self.db.conn().execute("ALTER TABLE moments ADD COLUMN last_ts INTEGER")
            self.db.conn().execute("ALTER TABLE moments ADD COLUMN merged INTEGER NOT NULL DEFAULT 0")
        self.db.conn().execute("CREATE INDEX IF NOT EXISTS moments_window_ts ON moments(source, app_lc, window_lc, ts)")
        self.fts_secure = self._fts_secure_delete()
        self._init_counters()
        self.scrub_pending = False  # a scrub could not truncate the WAL (a reader held on); the next ingest pass retries

    def _fts_secure_delete(self) -> bool:
        """Turn on FTS5 secure-delete (stored in the table's config, so once is enough). Without it a deleted chunk's
        terms stay in the index pages until a merge. False on SQLite older than 3.42: `scrub()` then optimizes instead."""
        c = self.db.conn()
        row = c.execute("SELECT v FROM chunks_fts_config WHERE k = 'secure-delete'").fetchone()
        if row is not None and int(row[0]):
            return True
        try:
            c.execute("INSERT INTO chunks_fts(chunks_fts, rank) VALUES ('secure-delete', 1)")
            return True
        except sqlite3.OperationalError:
            return False

    def _init_counters(self) -> None:
        """Create the status counters, counting once from the rows when they are new (or were reset)."""
        c = self.db.conn()
        c.executescript(COUNTER_TRIGGERS)
        if self.get_meta("counters") == "1":
            return
        with self.db.tx(immediate=True) as c:  # the triggers exist now, so no write between count and flag is missed
            c.execute("DELETE FROM counters")
            c.executemany("INSERT INTO counters(key, n) VALUES (?, (SELECT count(*) FROM moments WHERE source = ?))",
                          [(f"moments:{src}", src) for src in SOURCES])
            c.execute("INSERT INTO counters(key, n) VALUES ('merged', (SELECT coalesce(sum(merged), 0) FROM moments))")
            c.execute("INSERT INTO meta(key, value) VALUES ('counters', '1') ON CONFLICT(key) DO UPDATE SET value = excluded.value")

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
    def add(self, moments: list[Moment], now: datetime | None = None, merge_similarity: float | None = None,
            counts: dict | None = None) -> tuple[int, int, int]:
        """Insert moments (already redacted and exclusion-checked). Returns (added, duplicates, merged).

        With `merge_similarity`, a screen or input moment whose words overlap at least that much (Jaccard) with the
        latest moment of the same app and window from the previous 10 minutes is merged into it: only its new lines
        are appended, and the span (last_ts) is extended. Its ref is remembered, so re-reads stay duplicates.

        Moments inside a forgotten range are skipped, checked inside this write transaction: a page fetched from the
        capture service before a Forget can never land after it. `counts["forgotten"]` is increased by how many.
        """
        now_us = to_us(now or datetime.now(timezone.utc))
        added = dup = merged = skipped = 0
        with self.db.tx(immediate=True) as c:  # the write lock first, so the forgotten ranges read next are current
            ranges = self.forgotten()
            for m in moments:
                if not m.text.strip():
                    continue
                if ranges and self.is_forgotten(m.ts, ranges):
                    skipped += 1
                    continue
                if c.execute("SELECT 1 FROM moments WHERE ref = ? UNION ALL SELECT 1 FROM merged_refs WHERE ref = ? LIMIT 1", (m.ref, m.ref)).fetchone():
                    dup += 1
                    continue
                ts, app_lc, win_lc = to_us(m.ts), (m.app or "").lower(), (m.window or "").lower()
                meta = label(m.app, m.window, m.url, m.speaker)
                if merge_similarity is not None and m.source in ("screen", "input"):
                    prev = c.execute(
                        "SELECT id, text, coalesce(last_ts, ts), app, window, url, speaker FROM moments WHERE source = ? "
                        "AND app_lc = ? AND window_lc = ? AND ts BETWEEN ? AND ? ORDER BY ts DESC LIMIT 1",
                        (m.source, app_lc, win_lc, ts - MERGE_SPAN_US, ts)).fetchone()
                    if prev is not None and similarity(prev[1], m.text) >= merge_similarity:
                        lines = new_lines(prev[1], m.text)
                        if len(prev[1]) + sum(len(x) + 1 for x in lines) <= MAX_MERGED_CHARS:
                            # the new lines join the stored moment, so they carry its label (its URL may differ from this grab's)
                            self._append_lines(c, prev[0], prev[1], lines, label(*prev[3:7]))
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
        if counts is not None and skipped:
            counts["forgotten"] = counts.get("forgotten", 0) + skipped
        return added, dup, merged

    def compact(self, merge_similarity: float = 0.9) -> dict:
        """Merge near-duplicate moments that are already stored (same rule as at ingest). Returns counts. Names stored
        before cleaning are cleaned, and their chunks relabelled, so every chunk's label is its moment's."""
        from .capture import clean_name

        before_m = self.db.conn().execute("SELECT count(*) FROM moments").fetchone()[0]
        before_c = self.db.conn().execute("SELECT count(*) FROM chunks").fetchone()[0]
        removed = relabelled = 0
        with self.db.tx(immediate=True) as c:
            rows = c.execute("SELECT id, app, window, url, speaker FROM moments").fetchall()
            for mid, app, window, url, speaker in rows:  # names stored before cleaning
                ca, cw = clean_name(app), clean_name(window)
                if (ca, cw) != (app, window):
                    c.execute("UPDATE moments SET app = ?, app_lc = ?, window = ?, window_lc = ? WHERE id = ?",
                              (ca, (ca or "").lower(), cw, (cw or "").lower(), mid))
                relabelled += _relabel(c, mid, label(ca, cw, url, speaker))
            rows = c.execute("SELECT id, ts, source, app_lc, window_lc, app, window, url, speaker, text, coalesce(last_ts, ts), merged "
                             "FROM moments WHERE source IN ('screen','input') ORDER BY source, app_lc, window_lc, ts").fetchall()
            anchor = None  # [id, ts, key, text, last_ts, meta]
            for r in rows:
                key = (r[2], r[3], r[4])
                meta = label(r[5], r[6], r[7], r[8])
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
                "chunks_before": before_c, "chunks_after": after_c, "labels_rebuilt": relabelled}

    def purge_excluded(self, ex: Exclusions) -> int:
        """Delete stored moments that match the exclusions (run when the exclusion rules change), down to the bytes."""
        clause = exclusion_clause(ex)
        if clause is None:
            return 0
        with self.db.tx(immediate=True) as c:
            ids = [r[0] for r in c.execute(f"SELECT m.id FROM moments m WHERE NOT ({clause.sql})", clause.params)]
            self._delete_ids(c, ids)
        if ids:
            self.scrub()
        return len(ids)

    def _delete_ids(self, c, ids: list[int], keep_refs: bool = False) -> None:
        """Delete moments with their chunks, vectors and (unless kept) merged refs, inside the caller's transaction."""
        if not ids:
            return
        bulk = self.fts_secure and self._chunk_count(c, ids) > FTS_SECURE_MAX_CHUNKS
        if bulk:  # plain deletes now, then one merge drops them from every page (all inside this transaction)
            c.execute("INSERT INTO chunks_fts(chunks_fts, rank) VALUES ('secure-delete', 0)")
        self._delete_rows(c, ids, keep_refs)
        if bulk:
            c.execute("INSERT INTO chunks_fts(chunks_fts, rank) VALUES ('secure-delete', 1)")
            c.execute("INSERT INTO chunks_fts(chunks_fts) VALUES ('optimize')")

    @staticmethod
    def _chunk_count(c, ids: list[int]) -> int:
        n = 0
        for i in range(0, len(ids), 500):
            part = ids[i: i + 500]
            n += c.execute(f"SELECT count(*) FROM chunks WHERE moment_id IN ({','.join('?' * len(part))})", part).fetchone()[0]
            if n > FTS_SECURE_MAX_CHUNKS:
                break
        return n

    @staticmethod
    def _delete_rows(c, ids: list[int], keep_refs: bool) -> None:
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
        so ingest never brings it back even if the capture service still holds a copy. Then scrub, so the text is gone
        from the files too; `scrubbed` False means a reader held the WAL and the next ingest pass finishes the job."""
        with self.db.tx(immediate=True) as c:
            rows = c.execute("SELECT id, source FROM moments WHERE ts <= ? AND coalesce(last_ts, ts) >= ?",
                             (to_us(end), to_us(start))).fetchall()  # any moment whose span overlaps the range
            self._delete_ids(c, [r[0] for r in rows])
            ranges = self.forgotten()
            ranges.append((to_us(start), to_us(end)))
            c.execute("INSERT INTO meta(key, value) VALUES ('forgotten', ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                      (json.dumps(sorted(ranges)),))
        return {"moments": len(rows), "by_source": dict(Counter(r[1] for r in rows)), "scrubbed": self.scrub()}

    def scrub(self) -> bool:
        """Make deleted rows unrecoverable from memory.sqlite, -wal and -shm.

        The deletes already zeroed table, index and freed pages (secure_delete) and removed the chunks' terms from the
        full-text pages (FTS5 secure-delete). What is left is the WAL, which still holds the page versions written before
        the delete; a truncating checkpoint copies the current pages home and cuts the WAL to zero bytes. The -shm file
        only maps page numbers to WAL frames and never holds content.
        """
        try:
            if not self.fts_secure:  # old SQLite: merge every segment, which drops deleted entries
                with self.db.tx(immediate=True) as c:
                    c.execute("INSERT INTO chunks_fts(chunks_fts) VALUES ('optimize')")
            ok = self.db.checkpoint()
        except sqlite3.Error:  # the delete itself has committed; never turn it into a failure, retry the scrub later
            ok = False
        self.scrub_pending = not ok
        return ok

    def upgrade(self, mask: Callable[[str | None, str | None, str | None], tuple[str | None, str | None, str | None]]) -> dict | None:
        """Bring an index written by an older memoryd up to STORAGE_VERSION, once. None when it already is.

        `mask(window, url, speaker)` returns the values as ingest now stores them. Old rows are masked in place, every
        chunk's label is rebuilt from its moment's columns as ingest now writes it (an older memoryd, or a `compact` that
        cleaned names, could leave a chunk with another), the full-text index is rebuilt (its pages held the old window
        titles, and the terms of chunks deleted before secure-delete was on), and VACUUM rewrites the file so free pages
        from earlier deletes are gone too.
        """
        if int(self.get_meta("storage_version") or 1) >= STORAGE_VERSION:
            return None
        t0 = time.perf_counter()
        changed = relabelled = 0
        with self.db.tx(immediate=True) as c:
            for mid, app, window, url, speaker in c.execute("SELECT id, app, window, url, speaker FROM moments").fetchall():
                w, u, sp = mask(window, url, speaker)
                if (w, u, sp) != (window, url, speaker):
                    changed += 1
                    c.execute("UPDATE moments SET window = ?, window_lc = ?, url = ?, domain = ?, speaker = ? WHERE id = ?",
                              (w, (w or "").lower(), u, domain_of(u), sp, mid))
                # every chunk, not only a changed moment's: the rebuild below then indexes the labels ingest now stores
                relabelled += c.execute("UPDATE chunks SET meta = ? WHERE moment_id = ? AND meta <> ?",
                                        (label(app, w, u, sp), mid, label(app, w, u, sp))).rowcount
            c.execute("INSERT INTO chunks_fts(chunks_fts) VALUES ('rebuild')")
        try:
            self.db.conn().execute("VACUUM")
        except sqlite3.OperationalError as e:  # locked by another process: start anyway, and redo the upgrade next start
            return {"moments_masked": changed, "labels": relabelled, "scrubbed": self.scrub(), "vacuumed": False, "error": str(e),
                    "seconds": round(time.perf_counter() - t0, 1)}
        self.set_meta("storage_version", str(STORAGE_VERSION))
        return {"moments_masked": changed, "labels": relabelled, "scrubbed": self.scrub(), "vacuumed": True,
                "seconds": round(time.perf_counter() - t0, 1)}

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
        if ids:
            self.scrub()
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
    def _chunk_floor(self, start: datetime) -> int:
        """The lowest chunk id of any moment at or after `start`. A full-text match below it cannot be in the window, so
        FTS5 skips those doclist entries instead of joining every match from all time. A pure speed-up: bm25 still
        uses the whole index's statistics. (INDEXED BY: without it the planner walks every row in id order for min().)"""
        r = self.db.conn().execute("SELECT min(c.id) FROM moments m INDEXED BY moments_ts JOIN chunks c ON c.moment_id = m.id "
                                   "WHERE m.ts >= ?", (to_us(start),)).fetchone()
        return r[0] if r[0] is not None else 1 << 62

    def scoped_search(self, scope: CompiledScope, fts: str | None, limit: int) -> list[Hit]:
        """Best chunks inside the scope. The scope is part of the WHERE clause, so it applies before ranking and LIMIT."""
        c = self.db.conn()
        if fts:
            sql = (
                f"SELECT c.id AS chunk_id, c.text AS chunk_text, bm25(chunks_fts, {BM25_WEIGHTS[0]}, {BM25_WEIGHTS[1]}) AS score, {_MOMENT_COLS} "
                "FROM chunks_fts JOIN chunks c ON c.id = chunks_fts.rowid JOIN moments m ON m.id = c.moment_id "
                f"WHERE chunks_fts MATCH ? AND chunks_fts.rowid >= ? AND {scope.where} ORDER BY score, m.ts DESC LIMIT ?"
            )
            rows = c.execute(sql, [fts, self._chunk_floor(scope.start), *scope.params, limit]).fetchall()
        else:  # no usable keywords: most recent moments in scope
            sql = (
                f"SELECT c.id AS chunk_id, c.text AS chunk_text, 0.0 AS score, {_MOMENT_COLS} "
                "FROM moments m JOIN chunks c ON c.moment_id = m.id AND c.seq = 0 "
                f"WHERE {scope.where} ORDER BY m.ts DESC LIMIT ?"
            )
            rows = c.execute(sql, [*scope.params, limit]).fetchall()
        return [Hit(_row_to_stored(r), r["chunk_id"], r["chunk_text"], r["score"]) for r in rows]

    # ------------------------------------------------------------------ vectors
    def embed_pending(self, embedder, batch: int = 32, max_batches: int | None = None, budget_s: float | None = None,
                      stop: Callable[[], bool] | None = None) -> int:
        """Embed chunks that have no vector for this embedder's model yet. Returns how many vectors were stored.

        Runs outside any lock, in small batches: the model runs with no transaction open, then one short transaction
        stores the batch. A vector is stored only if its chunk still exists with the same text, so a Forget (or a
        reused chunk id) between reading and storing never leaves a vector derived from deleted text. Stops after
        `max_batches`, after `budget_s` seconds, or when `stop()` says so; the rest waits for the next call.
        """
        from .embed import pack

        done, t0, n = 0, time.perf_counter(), 0
        skip = 0  # chunk ids below this were tried in this call (a vanished chunk is not retried forever)
        while max_batches is None or n < max_batches:
            if (stop is not None and stop()) or (budget_s is not None and time.perf_counter() - t0 >= budget_s):
                break
            n += 1
            rows = self.db.conn().execute(
                "SELECT c.id, c.text FROM chunks c LEFT JOIN chunk_vecs v ON v.chunk_id = c.id AND v.model = ? "
                "WHERE v.chunk_id IS NULL AND c.id >= ? ORDER BY c.id LIMIT ?", (embedder.model, skip, batch)).fetchall()
            if not rows:
                break
            vecs = embedder.embed_passages([r[1] for r in rows])
            with self.db.tx(immediate=True) as c:
                cur = c.executemany(
                    "INSERT OR REPLACE INTO chunk_vecs(chunk_id, model, embedding) "
                    "SELECT ?, ?, ? WHERE EXISTS (SELECT 1 FROM chunks WHERE id = ? AND text = ?)",
                    [(r[0], embedder.model, pack(v), r[0], r[1]) for r, v in zip(rows, vecs)])
                done += max(cur.rowcount, 0)
            skip = rows[-1][0] + 1
        return done

    def vector_search(self, scope: CompiledScope, qvec, model: str, limit: int, max_distance: float = VECTOR_MAX_DISTANCE) -> list[Hit]:
        """Nearest chunks inside the scope, by cosine distance. The scope is in the WHERE clause, so it applies before
        ranking, exactly as for keyword search. An exact scan over in-scope chunks (fast enough for one person's memory).

        Each distance is computed once: the materialized CTE keeps only ids and distances, and the text and metadata
        are read for the few rows that make the cut."""
        from .embed import pack

        sql = (
            "WITH d AS MATERIALIZED ("
            "  SELECT v.chunk_id AS chunk_id, m.ts AS ts, vec_distance_cosine(v.embedding, ?) AS score "
            "  FROM chunk_vecs v JOIN chunks c ON c.id = v.chunk_id JOIN moments m ON m.id = c.moment_id "
            f"  WHERE v.model = ? AND {scope.where}), "
            "best AS MATERIALIZED (SELECT chunk_id, ts, score FROM d WHERE score <= ? ORDER BY score, ts DESC LIMIT ?) "
            f"SELECT c.id AS chunk_id, c.text AS chunk_text, best.score AS score, {_MOMENT_COLS} "
            "FROM best JOIN chunks c ON c.id = best.chunk_id JOIN moments m ON m.id = c.moment_id ORDER BY best.score, best.ts DESC"
        )
        rows = self.db.conn().execute(sql, [pack(qvec), model, *scope.params, max_distance, limit]).fetchall()
        return [Hit(_row_to_stored(r), r["chunk_id"], r["chunk_text"], r["score"]) for r in rows]

    def vector_count(self, model: str) -> int:
        return self.db.conn().execute("SELECT count(*) FROM chunk_vecs WHERE model = ?", (model,)).fetchone()[0]

    def withheld(self, scope: CompiledScope, fts: str, cap: int = WITHHELD_CAP) -> Withheld:
        """For the owner's receipt only: how many *matching* moments in the search's time window were outside the
        scope, by first failed rule. Matches outside the time window are not counted (so `outside_time_window` no
        longer appears). Counting stops at `cap` moments; then `capped` is set and the count means "at least".

        This is an audit count. Agents never see it; they get one fixed note when it is non-zero.
        """
        case_sql, case_params = scope.reason_case()
        sql = (
            "SELECT reason, count(*) FROM ("
            "  SELECT reason FROM ("
            f"    SELECT DISTINCT m.id, {case_sql} AS reason "
            "    FROM chunks_fts JOIN chunks c ON c.id = chunks_fts.rowid JOIN moments m ON m.id = c.moment_id "
            "    WHERE chunks_fts MATCH ? AND chunks_fts.rowid >= ? AND m.ts BETWEEN ? AND ?"
            "  ) WHERE reason IS NOT NULL LIMIT ?"
            ") GROUP BY reason"
        )
        params = [*case_params, fts, self._chunk_floor(scope.start), to_us(scope.start), to_us(scope.end), cap]
        out = Withheld({r[0]: r[1] for r in self.db.conn().execute(sql, params)})
        out.capped = sum(out.values()) >= cap
        return out

    @staticmethod
    def _window_where(scope: CompiledScope | None, start: datetime | None, end: datetime | None) -> tuple[str, list]:
        if scope is not None:
            return scope.where, list(scope.params)
        return "m.ts BETWEEN ? AND ?", [to_us(start or datetime(1970, 1, 1, tzinfo=timezone.utc)), to_us(end or datetime.now(timezone.utc))]

    def _bounded(self, cols: str, where: str, params: list, limit: int, keep: str) -> tuple[list, bool]:
        """Rows of a window, oldest first, at most `limit`: the newest or the oldest ones, and whether some were left out."""
        if keep not in ("newest", "oldest"):
            raise ValueError("keep must be 'newest' or 'oldest'")
        order = "DESC" if keep == "newest" else "ASC"
        rows = self.db.conn().execute(f"SELECT {cols} FROM moments m WHERE {where} ORDER BY m.ts {order}, m.id {order} LIMIT ?",
                                      [*params, limit + 1]).fetchall()
        truncated = len(rows) > limit
        rows = rows[:limit]
        if keep == "newest":
            rows.reverse()
        return rows, truncated

    def read_window(self, scope: CompiledScope | None = None, start: datetime | None = None, end: datetime | None = None,
                    *, limit: int = WINDOW_LIMIT, keep: str = "newest") -> Window:
        """Whole moments, oldest first: inside an agent's compiled scope, or (scope None) the owner's own range.

        At most `limit`. When the window holds more, the newest are kept (or the oldest, for a forward page from the
        window's start) and the Window says it was truncated and where it was cut, so a receipt can say so.
        """
        where, params = self._window_where(scope, start, end)
        rows, truncated = self._bounded(_MOMENT_COLS, where, params, limit, keep)
        moments = [_row_to_stored(r).moment for r in rows]
        cutoff = (moments[0].ts if keep == "newest" else moments[-1].ts) if truncated and moments else None
        return Window(moments, truncated, keep, cutoff)

    def moments_in(self, scope: CompiledScope | None = None, start: datetime | None = None, end: datetime | None = None,
                   limit: int | None = None) -> list[Moment]:
        """`read_window(...).moments`, for existing callers. Without `limit`, up to WINDOW_LIMIT of the newest moments.
        An explicit `limit` is a forward page from the window's start (the gate's read-forward-from-a-start), so the
        oldest are kept. Use read_window to learn whether the read was truncated."""
        if limit is None:
            return self.read_window(scope, start, end).moments
        return self.read_window(scope, start, end, limit=limit, keep="oldest").moments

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

    def classify_window(self, scope: CompiledScope, start: datetime, end: datetime, limit: int = CLASSIFY_LIMIT) -> Window:
        """Stored moments in [start, end] (the newest `limit`, oldest first) with visible/hidden and the first failed
        rule (the lens overlay), and whether older ones were left out."""
        case_sql, case_params = scope.reason_case()
        rows, truncated = self._bounded(f"m.id, m.ts, {case_sql} AS reason", "m.ts BETWEEN ? AND ?",
                                        [*case_params, to_us(start), to_us(end)], limit, "newest")
        items = [{"id": r[0], "visible": r[2] is None, "reason": r[2]} for r in rows]
        return Window(items, truncated, "newest", from_us(rows[0][1]) if truncated and rows else None)

    def classify(self, scope: CompiledScope, start: datetime, end: datetime, limit: int = CLASSIFY_LIMIT) -> list[dict]:
        """`classify_window(...).items`, for existing callers."""
        return self.classify_window(scope, start, end, limit).items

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
        """Counts for the console's status (polled every few seconds): trigger-kept counters and two index lookups."""
        c = self.db.conn()
        counters = {r[0]: r[1] for r in c.execute("SELECT key, n FROM counters")}
        by_source = {k.split(":", 1)[1]: n for k, n in counters.items() if k.startswith("moments:") and n}
        first = c.execute("SELECT min(ts) FROM moments").fetchone()[0]
        last = c.execute("SELECT max(ts) FROM moments").fetchone()[0]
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
            "merged_total": counters.get("merged", 0),
        }

    def add_excluded(self, n: int) -> None:
        if n:
            self.set_meta("excluded_total", str(int(self.get_meta("excluded_total") or 0) + n))

    def raw_dump(self) -> str:
        """Everything stored, as SQL text (tests use it to prove what never reached the index)."""
        return "\n".join(self.db.conn().iterdump())
