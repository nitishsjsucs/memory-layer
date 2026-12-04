"""Index benchmark on a synthetic memory of 100k moments (not part of the test run).

    uv run python bench/bench_index.py                 # 100k moments over 60 days, in a temporary folder
    uv run python bench/bench_index.py --moments 20000 --keep /tmp/ml-bench

Builds the index through `MemoryIndex.add` (the same path ingest uses), stores a 384-dimension vector per chunk (the size
of the default local model), then prints the median of several runs for each read the gate and the console make, and
the cost of writes. It also checks correctness: a 30-day read must include the newest day.

Only invented words, apps and sites are used (Orbit is the sample company), so the data holds nothing personal.
"""

from __future__ import annotations

import argparse
import random
import shutil
import statistics
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import numpy as np  # noqa: E402  (fastembed already depends on it)

from memoryd.capture import Moment  # noqa: E402
from memoryd.index import MemoryIndex, fts_query  # noqa: E402
from memoryd.policy import Exclusions, Grant  # noqa: E402
from memoryd.retrieval import IndexRetriever  # noqa: E402
from memoryd.scope import compile_scope  # noqa: E402

DIM = 384
MODEL = "bench-384"
APPS = [("Google Chrome", True), ("Code", False), ("Cursor", False), ("Terminal", False), ("Slack", False),
        ("Linear", False), ("Notion", False), ("Figma", False), ("Zoom", False), ("Mail", False), ("Safari", True), ("Arc", True)]
SITES = ["github.com", "support.orbitpay.dev", "dashboard.stripe.com", "docs.orbit.dev", "linear.app", "status.orbit.io",
         "news.example.com", "stackoverflow.com", "orbit.atlassian.net", "calendar.orbit.dev"]
WINDOWS = ["Refund request #{n} — Orbit Support", "Pull Request #{n} · orbit/orbit-api", "deploy.yaml — orbit-api",
           "#support", "#eng-incidents", "Incident {n} — Orbit status", "Sprint {n} planning", "Q{q} roadmap",
           "orbit-api — zsh", "webhooks.py — orbit-api", "Design review {n}", "Invoice {n}"]
QUERIES = ["webhook deploy failure signature", "refund order customer damaged", "sprint planning roadmap",
           "incident latency database", "invoice payment pending"]


class FixedEmbedder:
    """Returns stored vectors, so the timings measure the index, not the model."""

    model = MODEL
    dim = DIM

    def __init__(self, rng):
        self.rng = rng

    def embed_query(self, text):
        v = self.rng.standard_normal(DIM).astype(np.float32)
        return list(map(float, v / np.linalg.norm(v)))

    def embed_passages(self, texts):
        return [self.embed_query(t) for t in texts]


def vocabulary(rng: random.Random, n: int = 6000) -> list[str]:
    base = ("webhook deploy failure signature refund order customer damaged sprint planning roadmap incident latency "
            "database invoice payment pending orbit support ticket merge review branch staging production retry backoff "
            "charge card amount shipping reply statement design figma frame component token rotate secret config build "
            "test flaky pipeline release version migration schema index query cache timeout error trace span metric").split()
    letters = "abcdefghijklmnopqrstuvwxyz"
    words = list(base)
    while len(words) < n:
        words.append("".join(rng.choice(letters) for _ in range(rng.randint(4, 10))))
    return words


def make_moment(i: int, ts: datetime, rng: random.Random, words: list[str], weights: list[float]) -> Moment:
    r = rng.random()
    n = rng.randint(1000, 99999)
    if r < 0.1:
        text = " ".join(rng.choices(words, weights, k=rng.randint(30, 120)))
        return Moment(ref=f"audio:{i}", ts=ts, source="audio", text=text, speaker=rng.choice(["Dana", "Sam", None]), text_source="transcript")
    app, browser = rng.choice(APPS)
    window = rng.choice(WINDOWS).format(n=n, q=rng.randint(1, 4))
    url = f"https://{rng.choice(SITES)}/path/{n}" if browser else None
    text = " ".join(rng.choices(words, weights, k=rng.randint(40, 220)))
    source = "input" if r > 0.95 else "screen"
    return Moment(ref=f"frame:{i}", ts=ts, source=source, text=text, app=app, window=window, url=url,
                  text_source="input" if source == "input" else "accessibility")


def build(path: Path, n: int, days: int, now: datetime, seed: int) -> tuple[MemoryIndex, dict]:
    rng = random.Random(seed)
    nrng = np.random.default_rng(seed)
    words = vocabulary(rng)
    weights = [1.0 / (k + 1) ** 1.05 for k in range(len(words))]  # Zipf-like, as real text is
    idx = MemoryIndex(path)
    span = days * 86400
    times = sorted(now - timedelta(seconds=rng.uniform(0, span)) for _ in range(n))
    t0 = time.perf_counter()
    batch = 1000
    for i in range(0, n, batch):
        ms = [make_moment(i + j, ts, rng, words, weights) for j, ts in enumerate(times[i:i + batch])]
        idx.add(ms, now)
    t_add = time.perf_counter() - t0
    t0 = time.perf_counter()
    c = idx.db.conn()
    ids = [r[0] for r in c.execute("SELECT id FROM chunks ORDER BY id")]
    for i in range(0, len(ids), 5000):
        part = ids[i:i + 5000]
        vecs = nrng.standard_normal((len(part), DIM)).astype(np.float32)
        vecs /= np.linalg.norm(vecs, axis=1, keepdims=True)
        with idx.db.tx() as tx:
            tx.executemany("INSERT INTO chunk_vecs(chunk_id, model, embedding) VALUES (?,?,?)",
                           [(cid, MODEL, v.tobytes()) for cid, v in zip(part, vecs)])
    t_vec = time.perf_counter() - t0
    return idx, {"moments": n, "chunks": len(ids), "build_add_s": round(t_add, 1), "build_vectors_s": round(t_vec, 1)}


def timed(fn, runs: int) -> tuple[float, object]:
    out, samples = None, []
    for _ in range(runs):
        t0 = time.perf_counter()
        out = fn()
        samples.append((time.perf_counter() - t0) * 1000)
    return statistics.median(samples), out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--moments", type=int, default=100_000)
    ap.add_argument("--days", type=int, default=60)
    ap.add_argument("--runs", type=int, default=5)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--keep", help="build (or reuse) the index in this folder instead of a temporary one")
    args = ap.parse_args()

    now = datetime(2026, 12, 1, 18, 0, tzinfo=timezone.utc)
    folder = Path(args.keep) if args.keep else Path(tempfile.mkdtemp(prefix="ml-bench-"))
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "memory.sqlite"
    try:
        if path.exists():
            idx, info = MemoryIndex(path), {"reused": str(path)}
        else:
            idx, info = build(path, args.moments, args.days, now, args.seed)
        info["file_mb"] = round(path.stat().st_size / 1e6, 1)
        print("index:", info, flush=True)

        rng = np.random.default_rng(args.seed + 1)
        emb = FixedEmbedder(rng)
        grant = Grant(purpose="bench", sources=frozenset({"screen", "input", "audio"}),
                      allow_apps=frozenset({"code", "cursor", "terminal", "google chrome", "slack"}),
                      allow_url_domains=frozenset({"github.com", "docs.orbit.dev", "support.orbitpay.dev"}),
                      deny_window_globs=("*invoice*",), max_lookback_hours=24 * 7)
        ex = Exclusions(apps=frozenset({"1password"}), url_domains=frozenset({"paypal.com"}))
        start, end = now - timedelta(days=7), now
        scope = compile_scope(grant, start, end, ex)
        rows: list[tuple[str, float, str]] = []

        def per_query(label, fn):
            ms = [timed(lambda q=q: fn(q), args.runs)[0] for q in QUERIES]
            rows.append((label, statistics.median(ms), f"median over {len(QUERIES)} queries"))

        per_query("keyword search (7 days, pool 30)", lambda q: idx.scoped_search(scope, fts_query(q), 30))
        qv = emb.embed_query("x")
        per_query("vector search (7 days, pool 30)", lambda q: idx.vector_search(scope, qv, MODEL, 30, max_distance=1.0))
        retr = IndexRetriever(idx, emb, max_distance=1.0)
        per_query("hybrid retrieve (want 5)", lambda q: retr.retrieve(grant, q, start, end, ex, 6))
        per_query("withheld count", lambda q: idx.withheld(scope, fts_query(q)))

        t30, got = timed(lambda: idx.moments_in(None, now - timedelta(days=30), now), args.runs)
        newest = max((m.ts for m in got), default=None)
        oldest = min((m.ts for m in got), default=None)
        ok = newest is not None and newest >= now - timedelta(days=1)
        span = f"{len(got)} moments, {oldest:%m-%d} to {newest:%m-%d}" if got else "no moments"
        rows.append(("moments_in, 30 days", t30, f"{span}; newest day included: {'yes' if ok else 'NO'}"))
        window = getattr(idx, "read_window", None)
        if window is not None:
            w = window(None, now - timedelta(days=30), now)
            rows.append(("  read_window reports the cut", 0.0, f"truncated={w.truncated}, nothing before {w.cutoff:%m-%d %H:%M} read"
                         if w.cutoff else f"truncated={w.truncated}"))

        tstat, _ = timed(idx.stats, args.runs)
        rows.append(("index status (stats)", tstat, ""))

        rng2 = random.Random(args.seed + 2)
        words = vocabulary(rng2)
        weights = [1.0 / (k + 1) ** 1.05 for k in range(len(words))]
        fresh = [make_moment(10_000_000 + i, now + timedelta(seconds=i), rng2, words, weights) for i in range(1000)]
        tadd, _ = timed(lambda: idx.add(fresh, now), 1)
        rows.append(("add 1,000 moments (one transaction)", tadd, "write cost of ingest"))

        h0 = now - timedelta(days=10, hours=5)
        tf, out = timed(lambda: idx.delete_range(h0, h0 + timedelta(hours=1)), 1)
        rows.append(("Forget one hour (delete_range)", tf, f"{out.get('moments')} moments" + (", scrubbed" if out.get("scrubbed") else "")))
        d0 = now - timedelta(days=20)
        tf, out = timed(lambda: idx.delete_range(d0, d0 + timedelta(days=1)), 1)
        rows.append(("Forget one day (delete_range)", tf, f"{out.get('moments')} moments" + (", scrubbed" if out.get("scrubbed") else "")))

        print(f"\n{'operation':<40} {'ms':>9}  notes")
        for label, ms, note in rows:
            print(f"{label:<40} {ms:>9.1f}  {note}")
        return 0
    finally:
        if not args.keep:
            shutil.rmtree(folder, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
