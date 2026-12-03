"""Phase 3: the evaluation's headline claims hold, and a Hypothesis property test of push-down vs. the oracle."""

from datetime import datetime, timedelta, timezone

from hypothesis import given, settings
from hypothesis import strategies as st

from memoryd.capture import Moment
from memoryd.embed import HashEmbedder
from memoryd.evaluation import run_eval
from memoryd.index import MemoryIndex
from memoryd.policy import Exclusions, Grant
from memoryd.scope import compile_scope, in_scope


def test_scoped_systems_never_leak_and_push_down_survives_crowding():
    res = run_eval(None, seed=7, embedder=HashEmbedder(), quiet=True)
    s = res["systems"]
    for name in ("post_filter", "push_down", "push_down_hybrid"):
        assert s[name]["violations"] == 0 and s[name]["canaries_leaked"] == 0, name
    assert s["unscoped"]["violations"] > 0 and s["unscoped"]["canaries_leaked"] > 0
    assert s["output_masking"]["canaries_leaked"] == s["unscoped"]["canaries_leaked"]  # masking cannot enforce context
    assert s["push_down"]["by_kind"]["crowded"]["recall@5"] > s["post_filter"]["by_kind"]["crowded"]["recall@5"]


NOW = datetime(2026, 12, 3, 17, 0, tzinfo=timezone.utc)
APPS = st.sampled_from(["Code", "Terminal", "Google Chrome", "Slack", "Messages", "", None])
WINDOWS = st.sampled_from(["stripe.py", "Inbox - Gmail", "Bank statements", "Private Browsing", "zsh", "", None])
URLS = st.sampled_from([None, "https://github.com/x", "https://api.github.com/y", "https://notgithub.com", "https://www.github.com/z",
                        "https://dashboard.stripe.com", "stackoverflow.com/q/1", "http://[bad"])
moment_st = st.builds(
    lambda i, src, secs, app, win, url: Moment(ref=f"r:{i}", ts=NOW - timedelta(seconds=secs), source=src, text="webhook deploy",
                                               app=None if src == "audio" else app, window=None if src == "audio" else win,
                                               url=None if src == "audio" else url),
    st.integers(), st.sampled_from(["screen", "audio", "input"]), st.integers(0, 10 * 86400), APPS, WINDOWS, URLS)
grant_st = st.builds(
    lambda srcs, apps, sites, globs, hours: Grant(purpose="p", sources=frozenset(srcs), allow_apps=apps, allow_url_domains=sites,
                                                  deny_window_globs=tuple(globs), max_lookback_hours=hours),
    st.sets(st.sampled_from(["screen", "audio", "input"]), min_size=1),
    st.none() | st.frozensets(st.sampled_from(["Code", "Terminal", "Google Chrome", "Slack"])),
    st.none() | st.frozensets(st.sampled_from(["github.com", "stackoverflow.com", "stripe.com"])),
    st.lists(st.sampled_from(["*gmail*", "*bank*", "*private*", "zsh"]), max_size=3),
    st.sampled_from([1, 24, 168]))
excl_st = st.builds(lambda apps, globs, doms: Exclusions(apps=frozenset(apps), window_globs=tuple(globs), url_domains=frozenset(doms)),
                    st.sets(st.sampled_from(["messages", "slack"])), st.lists(st.sampled_from(["*private*"]), max_size=1),
                    st.sets(st.sampled_from(["stripe.com", "github.com"])))


@settings(max_examples=150, deadline=None)
@given(moments=st.lists(moment_st, min_size=1, max_size=40, unique_by=lambda m: m.ref), g=grant_st, ex=excl_st)
def test_push_down_equals_the_brute_force_oracle(tmp_path_factory, moments, g, ex):
    idx = MemoryIndex(tmp_path_factory.mktemp("h") / "m.sqlite")
    idx.add(moments)
    ids = {r[0]: r[1] for r in idx.db.conn().execute("SELECT ref, id FROM moments")}
    start = NOW - timedelta(hours=g.max_lookback_hours)
    expected = {ids[m.ref] for m in moments if in_scope(m, g, start, NOW, ex)[0]}
    assert idx.scope_ids(compile_scope(g, start, NOW, ex)) == expected
