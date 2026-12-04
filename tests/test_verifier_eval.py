"""The workflow verifier evaluation (`memoryd eval --verifier`): the publish check, on the drafts the recorded run
published, against one mutation at a time. These tests hold the evaluation to its claims: the controls pass, every
changed quote is refused unless it is still true, a restored mask and a citation outside access never get through, the
oracle would catch a weaker check, and a seed always gives the same cases."""

import json
import os
import subprocess
import sys

import pytest

from memoryd import verifier_eval as ve
from memoryd.cli import main
from memoryd.workflows import evidence


@pytest.fixture(scope="module")
def res():
    return ve.run_verifier_eval(seed=295, quiet=True)


def rows(res, **match):
    return [r for r in res["cases"] if all(r.get(k) == v for k, v in match.items())]


def test_it_runs_the_three_published_drafts_and_every_mutation(res):
    assert [d["title"] for d in res["drafts"]] == ["Handle a customer refund request", "Approve a new merchant for payouts",
                                                    "Ship an orbit-api release to production"]
    seen = {r["mutation"] for r in res["cases"]}
    assert set(ve.TEXT_MUTATIONS) | set(ve.CITATION_MUTATIONS) | set(ve.CONTROLS) == seen
    assert {r["kind"] for r in rows(res, group="citation")} == {"quote", "citation"}


def test_the_controls_are_all_saved_with_their_quotes(res):
    controls = rows(res, group="control")
    assert len(rows(res, mutation="unchanged")) == 3
    assert controls and all(r["outcome"] == "let_through" for r in controls), [r for r in controls if r["outcome"] != "let_through"]
    assert res["totals"]["false_refusals"] == 0


def test_a_changed_quote_is_refused_unless_it_is_still_true(res):
    quotes = [r for r in res["cases"] if r["kind"] == "quote" and r["group"] != "control"]
    assert quotes and not [r for r in quotes if r["outcome"] == "dropped"]  # a quote is kept or the publish is refused
    for r in quotes:
        if r["outcome"] == "let_through":
            assert r["why"] in ("still_in_moment", "in_other_moment") and r["still_true"] and r["names"], r
    for m in ("digit", "word", "swap", "append_clause", "other_quote", "restore_mask"):
        assert all(r["outcome"] == "refused" for r in rows(res, mutation=m)), m
    assert not [r for r in res["cases"] if r.get("why") == "unexplained"]
    assert res["totals"]["unexplained"] == 0
    # a dropped first or last clause is the only text change that gets through, and only because it is still true
    through = [r for r in quotes if r["outcome"] == "let_through"]
    assert {r["mutation"] for r in through} <= {"drop_clause"} and all("middle" not in r["detail"] for r in through)
    assert all(r["outcome"] == "refused" for r in rows(res, mutation="drop_clause") if "middle" in r["detail"])


def test_restoring_a_masked_value_is_refused_even_when_it_is_the_true_value(res):
    restored = rows(res, mutation="restore_mask")
    assert restored and all(r["outcome"] == "refused" for r in restored)
    true = [r for r in restored if "true value" in r["detail"]]
    assert true and all("[EMAIL]" in r["before"]["quote"] and "@" in r["after"]["quote"] for r in true)


def test_a_citation_outside_access_never_gets_through(res):
    outside = rows(res, mutation="outside_access")
    assert outside and not [r for r in outside if r["outcome"] == "let_through"]
    assert all(r["outcome"] == "refused" for r in outside if r["kind"] == "quote")
    assert all(r["outcome"] == "dropped" for r in outside if r["kind"] == "citation")
    assert all(r.get("real_but_out_of_scope") for r in outside)  # the moment and its text are real: only scope refuses


def test_bare_citations_are_checked_for_existence_and_scope_only(res):
    bare = [r for r in res["cases"] if r["kind"] == "citation"]
    assert bare and not [r for r in bare if r["outcome"] == "refused"]
    assert all(r["why"] == "bare_citation_exists" and r["still_true"] for r in bare if r["outcome"] == "let_through")


def test_the_oracle_catches_a_weaker_check(monkeypatch):
    """If the check accepted any quote at a real moment, the evaluation would report misses, not a clean table."""
    monkeypatch.setattr(evidence, "contains_quote", lambda text, quote: bool((quote or "").strip()))
    weak = ve.run_verifier_eval(seed=295, quiet=True)
    assert weak["totals"]["unexplained"] > 0
    assert all(r["outcome"] == "let_through" and r["why"] == "unexplained" for r in rows(weak, mutation="digit"))


def test_a_seed_always_gives_the_same_cases(res, tmp_path):
    assert main(["eval", "--verifier", "--seed", "295", "--out", str(tmp_path)]) == 0
    again = json.loads((tmp_path / "verifier.json").read_text())
    assert again["cases"] == json.loads(json.dumps(res["cases"])) and again["totals"] == res["totals"]
    assert (tmp_path / "verifier.md").read_text() == ve.report(res)
    other = ve.run_verifier_eval(seed=7, quiet=True)
    assert [r.get("detail") for r in other["cases"]] != [r.get("detail") for r in res["cases"]]


def test_the_cases_do_not_depend_on_the_hash_seed(tmp_path):
    """Python orders sets of strings by a per-process hash seed; the cases must not follow it. (Seeds 1 and 42 put two
    words that differ only in case in opposite orders, which once changed a case.)"""
    out = []
    for seed in ("1", "42"):
        d = tmp_path / seed
        subprocess.run([sys.executable, "-m", "memoryd", "eval", "--verifier", "--seed", "295", "--out", str(d)],
                       env={**os.environ, "PYTHONHASHSEED": seed}, check=True, capture_output=True)
        out.append((d / "verifier.json").read_text())
    assert out[0] == out[1]
