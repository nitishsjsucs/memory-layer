"""Near-duplicate grabs of one window merge into one moment; only new lines are added; forget covers the whole span."""

from datetime import timedelta

from memoryd.capture import Moment, clean_name, parse_hit
from memoryd.index import MemoryIndex, fts_query
from memoryd.policy import Grant
from memoryd.scope import compile_scope

from .conftest import NOW

PAGE = "\n".join(f"line {i}: service{i} in region{i} answered request{i} as healthy" for i in range(150))  # a real page is ~7k chars


def grab(i, secs, text, window="Deploys — Orbit", app="Google Chrome", source="screen"):
    return Moment(ref=f"frame:{i}", ts=NOW - timedelta(seconds=secs), source=source, text=text, app=app, window=window,
                  url="https://github.com/orbit/deploys")


def test_repeated_grabs_merge_and_keep_only_new_lines(tmp_path):
    idx = MemoryIndex(tmp_path / "m.sqlite")
    frames = [grab(1, 30, PAGE), grab(2, 27, PAGE), grab(3, 24, PAGE + "\nERROR: webhook signature mismatch on deploy 4512"),
              grab(4, 21, PAGE + "\nERROR: webhook signature mismatch on deploy 4512"), grab(5, 18, PAGE)]
    added, dup, merged = idx.add(frames, NOW, merge_similarity=0.9)
    assert (added, dup, merged) == (1, 0, 4)
    text, last, n = idx.db.conn().execute("SELECT text, last_ts, merged FROM moments").fetchone()
    assert text.count("webhook signature mismatch") == 1 and n == 4 and last is not None
    assert idx.add(frames, NOW, merge_similarity=0.9) == (0, 5, 0)  # re-reads are duplicates, not merged twice
    g = Grant(purpose="p", sources=frozenset({"screen"}), max_lookback_hours=24)
    hits = idx.scoped_search(compile_scope(g, NOW - timedelta(hours=1), NOW), fts_query("signature mismatch"), 5)
    assert hits and "signature mismatch" in hits[0].text and len(hits[0].text) < 200  # the new line is its own small chunk
    assert idx.stats()["merged_total"] == 4


def test_different_windows_far_apart_or_changed_pages_stay_separate(tmp_path):
    idx = MemoryIndex(tmp_path / "m.sqlite")
    frames = [grab(1, 3000, PAGE), grab(2, 2990, PAGE, window="Other tab"), grab(3, 2980, PAGE, app="Safari"),
              grab(4, 2000, PAGE),  # same window, 16 minutes later
              grab(5, 1990, "a completely different page about flaky pytest timeouts in CI")]
    assert idx.add(frames, NOW, merge_similarity=0.9) == (5, 0, 0)
    assert idx.add([grab(6, 1980, PAGE)], NOW) == (1, 0, 0)  # merging is off unless asked for


def test_forget_deletes_a_merged_moment_whose_span_overlaps(tmp_path):
    idx = MemoryIndex(tmp_path / "m.sqlite")
    idx.add([grab(1, 600, PAGE), grab(2, 120, PAGE + "\nnew line seen two minutes ago")], NOW, merge_similarity=0.9)
    out = idx.delete_range(NOW - timedelta(minutes=5), NOW)  # the moment began 10 minutes ago
    assert out["moments"] == 1 and idx.stats()["moments"] == 0
    assert idx.db.conn().execute("SELECT count(*) FROM merged_refs").fetchone()[0] == 0


def test_compact_merges_what_is_already_stored(tmp_path):
    idx = MemoryIndex(tmp_path / "m.sqlite")
    idx.add([grab(i, 60 - i * 3, PAGE + (f"\nextra {i}" if i % 2 else "")) for i in range(1, 9)], NOW)  # stored without merging
    out = idx.compact(0.9)
    assert out["moments_before"] == 8 and out["moments_after"] == 1 and out["chunks_after"] < out["chunks_before"]
    text = idx.db.conn().execute("SELECT text FROM moments").fetchone()[0]
    assert all(f"extra {i}" in text for i in (1, 3, 5, 7))
    assert idx.add([grab(4, 48, PAGE)], NOW, merge_similarity=0.9)[1] == 1  # a compacted ref is still a duplicate


def test_invisible_marks_are_removed_from_app_names():
    assert clean_name("‎WhatsApp") == "WhatsApp" and clean_name("‏") is None
    m = parse_hit({"type": "OCR", "content": {"frame_id": 1, "timestamp": "2026-12-03T22:00:00Z", "text": "hi", "app_name": "‎WhatsApp",
                                              "window_name": "‪Chat‬"}})
    assert m.app == "WhatsApp" and m.window == "Chat"


def test_compact_also_cleans_names_stored_before_cleaning(tmp_path):
    idx = MemoryIndex(tmp_path / "m.sqlite")
    idx.add([grab(1, 30, PAGE, app="\u200eWhatsApp", window="\u200eChat")], NOW)
    idx.compact(0.9)
    assert tuple(idx.db.conn().execute("SELECT app, app_lc, window FROM moments").fetchone()) == ("WhatsApp", "whatsapp", "Chat")
