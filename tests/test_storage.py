"""The index's storage promises: Forget is true down to the bytes, every stored string is masked, Forget cannot be raced,
reads that hit their limit keep the newest and say so, and status reads counters.

The byte checks read memory.sqlite, -wal and -shm while the index is still open, exactly as another process could.
"""

import random
import sqlite3
from collections import Counter
from datetime import timedelta

import pytest

from memoryd.capture import CaptureClient, Moment
from memoryd.embed import HashEmbedder, pack
from memoryd.index import MemoryIndex, fts_query
from memoryd.ingest import Ingestor, clean_url, mask_moment
from memoryd.ledger import Ledger
from memoryd.policy import Exclusions, Grant, load_policy
from memoryd.scope import compile_scope

from .conftest import NOW, POLICY, fixture_capture

MARK = "Quixotrombula"
REFS = ("frame:9000001", "frame:9000002", "frame:9000003")
WORDS = [w for w in (
    "deploy webhook signature refund order ticket review branch staging release retry backoff charge amount reply "
    "statement design frame component token config build pipeline migration schema index query cache timeout error "
    "trace metric planning roadmap incident latency database invoice payment pending support customer orbit").split()]


def marker_forms(marker: str = MARK) -> set[str]:
    """Every form the marker can take on disk: as written, lower-cased, a distinctive tail (FTS5 stores terms with the
    shared prefix of the previous term cut off), and the terms FTS5's tokenizer makes of it (stemmed)."""
    c = sqlite3.connect(":memory:")
    c.execute("CREATE VIRTUAL TABLE t USING fts5(x, tokenize='porter unicode61 remove_diacritics 2')")
    c.execute("CREATE VIRTUAL TABLE v USING fts5vocab(t, 'row')")
    c.execute("INSERT INTO t VALUES (?)", (marker,))
    terms = {r[0] for r in c.execute("SELECT term FROM v")}
    return {marker, marker.lower(), marker.lower()[-8:], *terms}


def residue(paths, needles) -> dict[str, list[str]]:
    """Which needles each file still contains, read byte by byte. `needles`: strings, or {label: bytes}."""
    named = needles if isinstance(needles, dict) else {n: n.encode() for n in needles}
    out = {}
    for p in paths:
        if not p.exists():
            continue
        raw = p.read_bytes()
        found = sorted(label for label, b in named.items() if b in raw)
        if found:
            out[str(p)] = found
    return out


def index_files(path):
    return [path, path.with_name(path.name + "-wal"), path.with_name(path.name + "-shm")]


def filler(i: int, ts, rng: random.Random) -> Moment:
    app = rng.choice(["Code", "Slack", "Google Chrome"])
    return Moment(ref=f"frame:{i}", ts=ts, source="screen", text=" ".join(rng.choices(WORDS, k=90)), app=app,
                  window=f"{rng.choice(WORDS)} {i}", url=f"https://docs.orbit.dev/{rng.choice(WORDS)}/{i}" if app == "Google Chrome" else None)


def marked_index(tmp_path):
    """An index with 600 ordinary moments and, 40 days ago, the marker in a moment's text, window and URL, in a merged
    grab (a second chunk and a merged_refs row) and in an audio moment's speaker; every chunk embedded."""
    idx = MemoryIndex(tmp_path / "memory.sqlite")
    rng = random.Random(4)
    old = NOW - timedelta(days=40)
    idx.add([filler(i, NOW - timedelta(minutes=7 * i), rng) for i in range(300)], NOW)
    idx.add([filler(1000 + i, old + timedelta(minutes=30 + i), rng) for i in range(300)], NOW)
    page = " ".join(rng.choices(WORDS, k=120))
    idx.add([Moment(REFS[0], old, "screen", f"Plan {MARK} for the launch\n{page}", app="Secretpad",
                    window=f"{MARK} plan — Orbit", url=f"https://orbit.example/docs/{MARK}?token={MARK}"),
             Moment(REFS[1], old + timedelta(minutes=2), "screen", f"Plan {MARK} for the launch\n{page}\nsigned off by {MARK} team",
                    app="Secretpad", window=f"{MARK} plan — Orbit", url=f"https://orbit.example/docs/{MARK}?token={MARK}"),
             Moment(REFS[2], old + timedelta(minutes=3), "audio", f"we agreed on {MARK} today", speaker=f"{MARK} Lee",
                    text_source="transcript")],
            NOW, merge_similarity=0.9)
    assert idx.db.conn().execute("SELECT count(*) FROM merged_refs").fetchone()[0] == 1
    emb = HashEmbedder()
    idx.embed_pending(emb)
    marked = [r[0] for r in idx.db.conn().execute("SELECT c.text FROM chunks c JOIN moments m ON m.id = c.moment_id "
                                                   "WHERE m.ref IN (?, ?)", REFS[:2])]
    assert len(marked) == 3  # two chunks of the first grab and the line the merged grab added
    needles = {n: n.encode() for n in (*marker_forms(), *REFS)}
    needles.update({f"vector of marked chunk {i}": pack(v) for i, v in enumerate(emb.embed_passages(marked))})
    assert idx.db.checkpoint()  # everything is in memory.sqlite's own pages now, not only in the WAL
    assert set(residue([tmp_path / "memory.sqlite"], needles).get(str(tmp_path / "memory.sqlite"), [])) == set(needles)
    return idx, needles


@pytest.mark.parametrize("bulk", [False, True], ids=["secure-delete", "bulk-merge"])
@pytest.mark.parametrize("path", ["forget", "retention", "exclusion"])
def test_every_deletion_path_leaves_nothing_on_disk(tmp_path, monkeypatch, path, bulk):
    if bulk:  # a big purge takes the other route: plain deletes, then one merge of the full-text index
        monkeypatch.setattr("memoryd.index.FTS_SECURE_MAX_CHUNKS", 0)
    idx, needles = marked_index(tmp_path)
    files = index_files(tmp_path / "memory.sqlite")
    before = residue(files, needles)
    assert set(sum(before.values(), [])) == set(needles), before  # the scan finds every form while it is stored

    old = NOW - timedelta(days=40)
    if path == "forget":
        out = idx.delete_range(old - timedelta(minutes=1), old + timedelta(minutes=5))
        assert out["moments"] == 2 and out["scrubbed"] is True
    elif path == "retention":
        assert idx.apply_retention(30, NOW) == 302
    else:
        assert idx.purge_excluded(Exclusions(apps=frozenset({"secretpad"}))) == 1
        idx.delete_range(old + timedelta(minutes=3), old + timedelta(minutes=3))  # the audio moment has no app

    assert residue(files, needles) == {}
    assert idx.db.conn().execute("SELECT count(*) FROM chunks_fts WHERE chunks_fts MATCH ?", (MARK,)).fetchone()[0] == 0
    assert idx.stats()["moments"] == (600 if path != "retention" else 300)


def test_a_reader_holding_the_wal_delays_the_scrub_and_the_next_pass_finishes_it(tmp_path):
    idx, needles = marked_index(tmp_path)
    files = index_files(tmp_path / "memory.sqlite")
    reader = sqlite3.connect(tmp_path / "memory.sqlite", isolation_level=None)
    reader.execute("PRAGMA busy_timeout=0")
    reader.execute("BEGIN")
    reader.execute("SELECT count(*) FROM moments").fetchone()  # a snapshot from before the delete
    idx.db.conn().execute("PRAGMA busy_timeout=200")
    old = NOW - timedelta(days=40)
    out = idx.delete_range(old - timedelta(minutes=1), old + timedelta(minutes=5))
    assert out["scrubbed"] is False and idx.scrub_pending
    reader.execute("COMMIT")
    reader.close()
    assert idx.scrub() is True and not idx.scrub_pending
    assert residue(files, needles) == {}


def test_an_old_index_is_masked_and_scrubbed_once(tmp_path):
    """An index written before this version: raw window titles and URLs, and earlier deletes that left their text in
    free pages and in the full-text index (no secure delete then). The upgrade masks, rebuilds and rewrites the file."""
    path = tmp_path / "memory.sqlite"
    idx = MemoryIndex(path)
    raw = sqlite3.connect(path, isolation_level=None)  # the old code: no secure_delete, no FTS5 secure-delete
    raw.execute("INSERT INTO chunks_fts(chunks_fts, rank) VALUES ('secure-delete', 0)")
    raw.execute("DELETE FROM meta WHERE key IN ('storage_version', 'counters')")
    raw.close()
    idx.db.close()
    idx = MemoryIndex(path)
    idx.db.conn().execute("PRAGMA secure_delete=OFF")
    idx.db.conn().execute("INSERT INTO chunks_fts(chunks_fts, rank) VALUES ('secure-delete', 0)")
    key = "sk_live_" + "4eC39HqLyjWDarjtT1zdp7dc"
    rng = random.Random(1)
    idx.add([filler(i, NOW - timedelta(minutes=i), rng) for i in range(200)], NOW)
    idx.add([Moment("frame:7001", NOW - timedelta(days=2), "screen", f"gone {MARK} " + " ".join(WORDS), app="Code",
                    window=f"{MARK} notes", url=f"https://x.dev/{MARK}"),
             Moment("frame:7002", NOW - timedelta(days=1), "screen", "kept " + " ".join(WORDS), app="Google Chrome",
                    window=f"deploy {key}", url=f"https://alice:pw@dash.orbit.dev/{key}/view?session=s3cr3tvalue#frag")], NOW)
    idx.db.conn().execute("DELETE FROM chunks WHERE moment_id = (SELECT id FROM moments WHERE ref = 'frame:7001')")
    idx.db.conn().execute("DELETE FROM moments WHERE ref = 'frame:7001'")
    idx.db.checkpoint()
    files = index_files(path)
    old_bytes = [*marker_forms(), key, "s3cr3tvalue", "alice:pw"]
    assert set(sum(residue(files, old_bytes).values(), [])) == set(old_bytes)  # the old format really left it behind
    idx.db.close()

    idx = MemoryIndex(path)
    pol = load_policy(POLICY)
    ing = Ingestor(fixture_capture(), idx, lambda: pol)
    out = ing.upgrade()
    assert out["moments_masked"] == 1 and out["scrubbed"] is True
    assert ing.upgrade() is None  # once
    m = idx.moments_by_refs(["frame:7002"])["frame:7002"]
    assert m.window == "deploy [API_KEY]" and m.url == "https://dash.orbit.dev/[API_KEY]/view?session"
    assert residue(files, old_bytes) == {}
    assert idx.stats()["moments"] == 201 and idx.owner_search("API_KEY")[0] == 1  # the full-text index was rebuilt


def _labels_out_of_step(idx) -> list:
    """Chunks whose label is not their moment's, as ingest now writes it."""
    from memoryd.index import label

    rows = idx.db.conn().execute("SELECT c.meta, m.app, m.window, m.url, m.speaker FROM chunks c JOIN moments m ON m.id = c.moment_id")
    return [r[0] for r in rows if r[0] != label(*r[1:])]


def _fts_in_step(idx) -> bool:
    try:  # the full-text index holds exactly the terms of the chunks' text and labels
        idx.db.conn().execute("INSERT INTO chunks_fts(chunks_fts, rank) VALUES ('integrity-check', 1)")
    except sqlite3.DatabaseError:
        return False
    return True


MARKED_APP = "\u200eWhatsApp"  # an invisible direction mark before the name, as some apps report it


def test_an_old_index_holding_a_label_with_an_invisible_mark_gets_every_label_rebuilt(tmp_path):
    """An older memoryd's compact cleaned a moment's app name but left its chunks' label (and the full-text index) with the
    direction mark. The upgrade rebuilds every chunk's label from its moment, so a search on the label finds it."""
    path = tmp_path / "memory.sqlite"
    idx = MemoryIndex(path)
    rng = random.Random(2)
    idx.add([filler(i, NOW - timedelta(minutes=i), rng) for i in range(20)], NOW)
    idx.add([Moment("frame:8001", NOW - timedelta(hours=3), "screen", "Lunch at noon? " + " ".join(WORDS), app=MARKED_APP,
                    window="Family chat")], NOW)
    c = idx.db.conn()
    assert c.execute("SELECT count(*) FROM chunks WHERE meta LIKE ?", (MARKED_APP + "%",)).fetchone()[0] >= 1
    c.execute("UPDATE moments SET app = 'WhatsApp', app_lc = 'whatsapp' WHERE ref = 'frame:8001'")  # the old compact
    c.execute("DELETE FROM meta WHERE key = 'storage_version'")  # the old format
    assert len(_labels_out_of_step(idx)) >= 1
    idx.db.close()

    idx = MemoryIndex(path)
    pol = load_policy(POLICY)
    out = Ingestor(fixture_capture(), idx, lambda: pol).upgrade()
    assert _labels_out_of_step(idx) == [] and _fts_in_step(idx)
    assert out["labels"] >= 1 and out["vacuumed"] is True
    assert not idx.db.conn().execute("SELECT count(*) FROM chunks WHERE instr(meta, char(8206))").fetchone()[0]
    hits = idx.db.conn().execute("SELECT count(*) FROM chunks_fts WHERE chunks_fts MATCH 'meta:whatsapp'").fetchone()[0]
    assert hits >= 1
    assert idx.get_meta("storage_version") == "2"  # STORAGE_VERSION stays 2: the upgrade simply does more


def test_compact_cleans_names_and_leaves_every_label_its_moments(tmp_path):
    idx = MemoryIndex(tmp_path / "memory.sqlite")
    base = " ".join(WORDS)
    idx.add([Moment(f"frame:{9000 + i}", NOW - timedelta(minutes=30 - i), "screen", f"{base} line {i}", app=MARKED_APP,
                    window="Family chat", url="https://web.whatsapp.com/") for i in range(3)], NOW)
    assert _labels_out_of_step(idx) == []  # stored as reported: the mark is in the name and in the label
    out = idx.compact()
    names = {r[0] for r in idx.db.conn().execute("SELECT app FROM moments")}
    assert names == {"WhatsApp"} and _labels_out_of_step(idx) == [] and _fts_in_step(idx)
    assert out["labels_rebuilt"] >= 1 and out["moments_after"] <= out["moments_before"]
    assert idx.compact()["labels_rebuilt"] == 0  # once consistent, compact changes no label


def test_ingest_masks_every_stored_string():
    key = "ghp_" + "a" * 30
    m = Moment("frame:1", NOW, "screen", f"token {key}", app="Code", window=f"repo — {key}", speaker=f"{key}",
               url=f"https://bob:hunter2@github.com/orbit/{key}?access_token={key}&tab=files#L10")
    masked, counts = mask_moment(m, ("API_KEY", "CARD"))
    assert key not in repr(masked) and "hunter2" not in repr(masked)
    assert masked.url == "https://github.com/orbit/[API_KEY]?access_token&tab" and counts["API_KEY"] == 4
    assert clean_url("https://x.dev/p?eyJhbGciOiJIUzI1NiJ9", ()) == "https://x.dev/p"  # a bare query part is dropped


def test_ingest_stores_urls_without_query_values(tmp_path):
    from memoryd.fixture_capture import WEEK_FIXTURE

    idx = MemoryIndex(tmp_path / "memory.sqlite")
    pol = load_policy(POLICY)
    Ingestor(fixture_capture(extra=(WEEK_FIXTURE,)), idx, lambda: pol, clock=lambda: NOW).run_once()
    urls = {r[0] for r in idx.db.conn().execute("SELECT url FROM moments WHERE url IS NOT NULL")}
    assert "https://dashboard.stripe.com/payments?order&refund" in urls  # parameter names stay: workflow steps differ by them
    assert not any("=" in u for u in urls)
    assert idx.db.conn().execute("SELECT count(*) FROM moments WHERE url LIKE '%orders/ORD-20911'").fetchone()[0] == 1  # paths stay


# ---------------------------------------------------------------------------------------------- Forget races
def test_a_page_fetched_before_a_forget_never_lands_after_it(tmp_path):
    idx = MemoryIndex(tmp_path / "memory.sqlite")
    pol = load_policy(POLICY)
    t = NOW - timedelta(hours=1)
    page = [Moment(f"frame:{i}", t + timedelta(seconds=i), "screen", f"page {i} " + " ".join(WORDS), app="Code") for i in range(5)]

    class ForgetsWhileFetching(CaptureClient):
        """The owner presses Forget after the capture service answered and before the page is stored."""

        def __init__(self):
            self.calls = 0

        def search(self, q, content_type="all", **kw):
            self.calls += 1
            if content_type != "ocr" or kw.get("offset"):
                return []
            idx.delete_range(t - timedelta(minutes=1), t + timedelta(minutes=1))
            return page

    rep = Ingestor(ForgetsWhileFetching(), idx, lambda: pol, clock=lambda: NOW).run_once()
    assert rep.added == 0 and rep.forgotten_skipped == 5 and idx.stats()["moments"] == 0
    counts = {}
    assert idx.add(page, NOW, counts=counts) == (0, 0, 0) and counts == {"forgotten": 5}


def test_embedding_never_stores_a_vector_for_deleted_text(tmp_path):
    idx = MemoryIndex(tmp_path / "memory.sqlite")
    idx.add([Moment(f"frame:{i}", NOW - timedelta(minutes=10 - i), "screen", f"chunk {i} " + " ".join(WORDS), app="Code")
             for i in range(4)], NOW)
    top = idx.db.conn().execute("SELECT max(id) FROM chunks").fetchone()[0]

    class ForgetDuringModel(HashEmbedder):
        """Forget lands while the model runs; a new grab then reuses the forgotten chunk's id."""
        fired = False

        def embed_passages(self, texts):
            if not self.fired:
                self.fired = True
                idx.delete_range(NOW - timedelta(minutes=7, seconds=30), NOW)
                idx.add([Moment("frame:99", NOW - timedelta(minutes=8), "screen", "a different grab " + " ".join(WORDS[:20]), app="Code")], NOW)
            return super().embed_passages(texts)

    emb = ForgetDuringModel()
    assert idx.embed_pending(emb) == 3  # the forgotten chunk's vector was not stored
    assert idx.embed_pending(emb) == 1  # the new grab, embedded from its own text
    rows = idx.db.conn().execute("SELECT c.id, c.text, v.embedding FROM chunks c JOIN chunk_vecs v ON v.chunk_id = c.id").fetchall()
    assert len(rows) == idx.db.conn().execute("SELECT count(*) FROM chunks").fetchone()[0] == 4
    assert all(r[2] == pack(HashEmbedder().embed_passages([r[1]])[0]) for r in rows)  # every vector matches its own text
    assert top in {r[0] for r in rows}  # the reused id carries the new grab's vector, not the forgotten one's


# ---------------------------------------------------------------------------------------------- reads that scale
def spread(idx, n=60):
    """n moments, one per hour, the newest an hour before NOW; inserted newest first so ids do not follow time."""
    idx.add([Moment(f"frame:{i}", NOW - timedelta(hours=i + 1), "screen", f"hour {i} webhook deploy " + " ".join(WORDS[:30]),
                    app="Code" if i % 3 else "Slack") for i in range(n)], NOW)


def test_a_full_window_keeps_the_newest_and_says_it_was_cut(tmp_path):
    idx = MemoryIndex(tmp_path / "memory.sqlite")
    spread(idx)
    w = idx.read_window(None, NOW - timedelta(days=30), NOW, limit=10)
    assert w.truncated and w.kept == "newest" and [m.ref for m in w.moments] == [f"frame:{i}" for i in range(9, -1, -1)]
    assert w.cutoff == NOW - timedelta(hours=10)
    full = idx.read_window(None, NOW - timedelta(days=30), NOW)
    assert not full.truncated and full.cutoff is None and len(full.moments) == 60
    assert [m.ref for m in idx.moments_in(None, NOW - timedelta(days=30), NOW)][-1] == "frame:0"
    page = idx.moments_in(None, NOW - timedelta(hours=5, minutes=30), NOW, limit=2)  # a forward page from a start
    assert [m.ref for m in page] == ["frame:4", "frame:3"]
    g = Grant("p", frozenset({"screen"}), allow_apps=frozenset({"code"}))
    scope = compile_scope(g, NOW - timedelta(days=30), NOW)
    cw = idx.classify_window(scope, NOW - timedelta(days=30), NOW, limit=6)
    assert cw.truncated and len(cw.items) == 6 and cw.cutoff == NOW - timedelta(hours=6)
    assert [x["visible"] for x in cw.items] == [True, True, False, True, True, False]  # hours 6..1 ago; Slack every third


def test_withheld_counts_only_inside_the_window_and_says_at_least(tmp_path):
    idx = MemoryIndex(tmp_path / "memory.sqlite")
    spread(idx)
    g = Grant("p", frozenset({"screen"}), allow_apps=frozenset({"code"}))
    scope = compile_scope(g, NOW - timedelta(hours=12, minutes=30), NOW)
    out = idx.withheld(scope, fts_query("webhook deploy"))
    assert out == Counter({"app_not_allowed": 4}) and not out.capped  # the Slack moments 1, 4, 7 and 10 hours ago
    capped = idx.withheld(scope, fts_query("webhook deploy"), cap=2)
    assert sum(capped.values()) == 2 and capped.capped
    assert "outside_time_window" not in idx.withheld(compile_scope(g, NOW - timedelta(hours=2), NOW), fts_query("webhook"))


def test_the_window_floor_and_single_distance_change_no_result(tmp_path):
    """Keyword search skips chunks below the window's lowest chunk id, and vector search computes each distance once.
    Both must return exactly what the plain queries return, also when chunk ids do not follow time."""
    from memoryd.index import _MOMENT_COLS, BM25_WEIGHTS

    idx = MemoryIndex(tmp_path / "memory.sqlite")
    spread(idx, 40)
    rng = random.Random(3)
    idx.add([filler(500 + i, NOW - timedelta(minutes=37 * i), rng) for i in range(40)], NOW)  # interleaved in time
    emb = HashEmbedder()
    idx.embed_pending(emb)
    g = Grant("p", frozenset({"screen"}), allow_apps=frozenset({"code", "google chrome"}))
    c = idx.db.conn()
    for hours in (3, 9, 30):
        scope = compile_scope(g, NOW - timedelta(hours=hours), NOW)
        for q in ("webhook deploy", "invoice payment pending", "orbit"):
            fts = fts_query(q)
            plain = c.execute(f"SELECT c.id, bm25(chunks_fts, {BM25_WEIGHTS[0]}, {BM25_WEIGHTS[1]}) AS score, {_MOMENT_COLS} "
                              "FROM chunks_fts JOIN chunks c ON c.id = chunks_fts.rowid JOIN moments m ON m.id = c.moment_id "
                              f"WHERE chunks_fts MATCH ? AND {scope.where} ORDER BY score, m.ts DESC LIMIT 15", [fts, *scope.params]).fetchall()
            assert [(h.chunk_id, h.score) for h in idx.scoped_search(scope, fts, 15)] == [(r[0], r[1]) for r in plain]
            qv = emb.embed_query(q)
            plain = c.execute(f"SELECT c.id, vec_distance_cosine(v.embedding, ?) AS score FROM chunk_vecs v JOIN chunks c ON c.id = v.chunk_id "
                              f"JOIN moments m ON m.id = c.moment_id WHERE v.model = ? AND {scope.where} AND score <= 0.9 "
                              "ORDER BY score, m.ts DESC LIMIT 15", [pack(qv), emb.model, *scope.params]).fetchall()
            assert [(h.chunk_id, h.score) for h in idx.vector_search(scope, qv, emb.model, 15, 0.9)] == [(r[0], r[1]) for r in plain]


def test_status_reads_counters_that_match_a_full_count(tmp_path):
    idx = MemoryIndex(tmp_path / "memory.sqlite")
    spread(idx, 30)
    page = "\n".join(f"line {i} of the same page" for i in range(40))
    idx.add([Moment(f"frame:{700 + i}", NOW - timedelta(minutes=30 - i), "screen", page + f"\nnew {i}", app="Code", window="w")
             for i in range(5)], NOW, merge_similarity=0.9)
    idx.add([Moment(f"frame:{800 + i}", NOW - timedelta(minutes=20 - i), "screen", page + f"\nmore {i}", app="Code", window="v")
             for i in range(4)], NOW)
    idx.compact(0.9)
    idx.add([Moment("audio:1", NOW - timedelta(minutes=5), "audio", "hello there", speaker="Sam")], NOW)
    idx.delete_range(NOW - timedelta(hours=3, minutes=30), NOW - timedelta(hours=2, minutes=30))
    c = idx.db.conn()

    def full() -> dict:
        return {"by_source": {r[0]: r[1] for r in c.execute("SELECT source, count(*) FROM moments GROUP BY source")},
                "merged_total": c.execute("SELECT coalesce(sum(merged), 0) FROM moments").fetchone()[0]}

    st = idx.stats()
    assert {"by_source": st["by_source"], "merged_total": st["merged_total"]} == full() and st["merged_total"] == 7
    assert st["moments"] == sum(full()["by_source"].values())
    expected = full()["by_source"]
    idx.db.close()
    assert MemoryIndex(tmp_path / "memory.sqlite").stats()["by_source"] == expected  # survives a restart


def test_receipts_are_durable_and_the_index_stays_fast(tmp_path):
    ledger, idx = Ledger(tmp_path / "ledger.sqlite"), MemoryIndex(tmp_path / "memory.sqlite")
    assert ledger.db.conn().execute("PRAGMA synchronous").fetchone()[0] == 2  # FULL
    assert idx.db.conn().execute("PRAGMA synchronous").fetchone()[0] == 1  # NORMAL
    assert idx.db.conn().execute("PRAGMA secure_delete").fetchone()[0] == 1
    assert ledger.db.conn().execute("PRAGMA secure_delete").fetchone()[0] == 0
