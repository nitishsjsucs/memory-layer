"""The scope compiler against the Python oracle, and the crowding case that motivates compiling scope into SQL."""

import json
import random
from datetime import timedelta

import pytest

from memoryd.capture import Moment
from memoryd.index import MemoryIndex
from memoryd.policy import Exclusions, Grant
from memoryd.retrieval import CapturePostFilter, IndexRetriever
from memoryd.scope import compile_scope, in_scope

from .conftest import NOW, fixture_capture

APPS = ["Code", "code", "Terminal", "Google Chrome", "Slack", "Messages", "1Password", "Figma", "", None]
WINDOWS = ["stripe.py — orbit-api", "Inbox — Gmail", "Statements — Bank", "Private Browsing", "zsh", "", None, "Secret plans", "*weird?title*"]
URLS = [None, None, "https://github.com/orbit/pr/1", "https://www.github.com/x", "https://api.github.com/v3", "https://notgithub.com/",
        "https://dashboard.stripe.com/webhooks", "stackoverflow.com/questions/1", "https://docs.python.org/3/", "http://[bad", "https://GitHub.com/caps"]
DOMAINS = ["github.com", "stackoverflow.com", "docs.python.org", "stripe.com"]
GLOBS = ["*gmail*", "*bank*", "*private*", "*secret*", "zsh", "*?title*"]


def random_moment(rng: random.Random, i: int) -> Moment:
    source = rng.choice(["screen", "screen", "audio", "input"])
    return Moment(
        ref=f"r:{i}", ts=NOW - timedelta(microseconds=rng.randrange(0, 10 * 24 * 3600 * 10**6)), source=source,
        text=rng.choice(["webhook deploy failed", "statement balance", "refund runbook", "hello"]),
        app=None if source == "audio" else rng.choice(APPS), window=None if source == "audio" else rng.choice(WINDOWS),
        url=None if source == "audio" else rng.choice(URLS), speaker="Priya" if source == "audio" else None,
    )


def random_grant(rng: random.Random) -> Grant:
    return Grant(
        purpose="p",
        sources=frozenset(rng.sample(["screen", "audio", "input"], rng.randint(1, 3))),
        allow_apps=None if rng.random() < 0.3 else frozenset(rng.sample([a for a in APPS if a], rng.randint(0, 4))),
        allow_url_domains=None if rng.random() < 0.3 else frozenset(rng.sample(DOMAINS, rng.randint(0, 3))),
        deny_window_globs=tuple(rng.sample(GLOBS, rng.randint(0, 3))),
        max_lookback_hours=rng.choice([1, 24, 72, 168]),
    )


def random_exclusions(rng: random.Random) -> Exclusions:
    return Exclusions(apps=frozenset(a.lower() for a in rng.sample(["1Password", "Messages", "Figma"], rng.randint(0, 2))),
                      window_globs=tuple(rng.sample(["*private*", "*bank*"], rng.randint(0, 1))),
                      url_domains=frozenset(rng.sample(["stripe.com", "github.com"], rng.randint(0, 1))))


def test_sql_scope_matches_the_python_oracle(tmp_path):
    rng = random.Random(295)
    index = MemoryIndex(tmp_path / "m.sqlite")
    moments = [random_moment(rng, i) for i in range(400)]
    index.add(moments)
    ids = {r[0]: r[1] for r in index.db.conn().execute("SELECT ref, id FROM moments")}
    for case in range(300):
        g, ex = random_grant(rng), random_exclusions(rng)
        start, end = NOW - timedelta(hours=g.max_lookback_hours), NOW - timedelta(hours=rng.choice([0, 0, 2]))
        scope = compile_scope(g, start, end, ex)
        expected = {ids[m.ref]: in_scope(m, g, start, end, ex) for m in moments}
        assert index.scope_ids(scope) == {i for i, (ok, _) in expected.items() if ok}, f"case {case}: {g} {ex}"
        got = {row["id"]: row["reason"] for row in index.classify(scope, NOW - timedelta(days=11), NOW)}
        assert got == {i: (why or None) for i, (ok, why) in expected.items()}, f"case {case}: reasons differ"


def test_fts_syntax_in_queries_is_inert(ienv):
    g = ienv["gate"]
    for q in ['webhook" OR "bank', "NEAR(webhook bank)", "statement*", "bank AND balance", "'; DROP TABLE moments; --", '"', "*"]:
        out = g.search_memory(ienv["tokens"]["cursor"], "coding_help", q)
        assert out["decision"] == "allow"
        assert "statement balance" not in " ".join(i["text"] for i in out["items"])
    assert ienv["index"].stats()["moments"] == 17


def _crowded_day(tmp_path, n_noise=200):
    """Many recent matches on an out-of-scope site, one older match on an allowed site."""
    moments = [{"type": "OCR", "time": f"14:{i // 60:02d}:{i % 60:02d}", "app": "Google Chrome", "window": "Webhooks — Stripe Dashboard",
                "url": "https://dashboard.stripe.com/webhooks", "text": f"webhook delivery {i} failed · webhook signature webhook retry"}
               for i in range(n_noise)]
    moments.append({"type": "OCR", "time": "09:00:00", "app": "Google Chrome", "window": "Fix webhook signature #318",
                    "url": "https://github.com/orbit/orbit-api/pull/318", "text": "Use the raw body for the webhook signature check"})
    path = tmp_path / "crowded.json"
    path.write_text(json.dumps({"moments": moments}))
    return path


def test_scope_in_the_query_survives_crowding_that_breaks_post_filtering(tmp_path):
    cap = fixture_capture(_crowded_day(tmp_path))
    g = Grant(purpose="coding_help", sources=frozenset({"screen"}), allow_apps=None,
              allow_url_domains=frozenset({"github.com"}), max_lookback_hours=24, max_items=3)
    start, end = NOW - timedelta(hours=24), NOW

    index = MemoryIndex(tmp_path / "m.sqlite")
    from memoryd.ingest import Ingestor
    from memoryd.policy import IngestRules

    class P:
        ingest = IngestRules(redact=(), exclude=Exclusions())

    Ingestor(cap, index, lambda: P, clock=lambda: NOW).run_once()
    pushed = IndexRetriever(index).retrieve(g, "webhook signature", start, end, None, 3)
    assert [c.moment.url for c in pushed.hits] == ["https://github.com/orbit/orbit-api/pull/318"]

    # The Phase 0 baseline asks the capture API for a page of matches and filters afterwards: the 200 newer
    # Stripe-dashboard matches fill every page, so the one allowed moment never reaches the gate.
    post = CapturePostFilter(cap).retrieve(g, "webhook signature", start, end, None, 3)
    assert post.hits == [] and sum(post.withheld.values()) > 0


@pytest.mark.parametrize("glob", ["[abc]*", "*[!x]"])
def test_policy_rejects_globs_sql_and_python_would_read_differently(tmp_path, glob):
    from memoryd.policy import PolicyError, load_policy

    f = tmp_path / "p.yaml"
    f.write_text(f"purposes: {{p: {{}}}}\nclients: {{a: {{grants: {{p: {{sources: [screen], deny_window_globs: ['{glob}']}}}}}}}}\n")
    with pytest.raises(PolicyError, match="only \\* and \\?"):
        load_policy(f)
