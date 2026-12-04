"""The store registry: Forget reaches every registered store, and one failing store never stops the others."""

from datetime import timedelta

import pytest

from memoryd.stores import StoreRegistry

from .conftest import NOW
from .test_workflows import make_rt


def test_a_store_holding_memory_must_say_how_to_forget():
    reg = StoreRegistry()
    with pytest.raises(ValueError):
        reg.register("notes", holds="memory", paths=lambda: [])
    reg.register("notes", holds="memory", paths=lambda: [], forget=lambda a, b: 1)
    with pytest.raises(ValueError):
        reg.register("notes", holds="none", paths=lambda: [])


def test_forget_runs_every_store_and_reports_the_one_that_failed(tmp_path, monkeypatch):
    monkeypatch.delenv("MEMORYLAYER_POLICY", raising=False)
    rt = make_rt(tmp_path)
    seen = []

    def broken(start, end):
        raise RuntimeError("disk full")

    rt.stores.register("broken", holds="memory", paths=lambda: [], forget=broken)
    rt.stores.register("after", holds="memory", paths=lambda: [], forget=lambda a, b: seen.append((a, b)) or {"removed": 2})
    # the workflows store reads the range before the index deletes it; the index still runs even when a store fails
    assert [s.name for s in rt.stores.all()][:2] == ["workflows", "index"]

    out = rt.forget(NOW - timedelta(hours=24), NOW)
    assert out["index"]["moments"] > 0 and out["stores"] == {"after": {"removed": 2}} and len(seen) == 1
    assert out["errors"] == {"broken": "RuntimeError: disk full"}
    receipt = rt.ledger.receipts.read()[-1]
    assert receipt["tool"] == "forget" and receipt["deleted"]["errors"] == out["errors"]  # the receipt is always written


def test_every_registered_store_names_its_files(tmp_path, monkeypatch):
    monkeypatch.delenv("MEMORYLAYER_POLICY", raising=False)
    rt = make_rt(tmp_path)
    described = {d["name"]: d for d in rt.stores.describe()}
    assert described["index"]["forget"] and any(p.endswith("memory.sqlite") for p in described["index"]["paths"])
    assert described["workflows"]["holds"] == "memory"


def test_after_forget_no_file_under_the_home_holds_the_marker(tmp_path, monkeypatch):
    """The whole data folder, byte by byte: plant a marker in the sample week (text, window title, URL path and query),
    let the scripted workflow agents cite it and a skill draft repeat it, forget its day, then read every file."""
    from pathlib import Path

    from memoryd.config import Settings
    from memoryd.fixture_capture import WEEK_FIXTURE
    from memoryd.runtime import build_runtime

    from . import test_workflows as tw
    from .conftest import fixture_capture
    from .test_storage import MARK, marker_forms, residue

    monkeypatch.delenv("MEMORYLAYER_POLICY", raising=False)
    order = f"ORD-20911-{MARK}"  # the first refund run's order: in its texts, the order page's window and URL, and the agents' quotes
    week = tmp_path / "week.json"
    week.write_text(WEEK_FIXTURE.read_text(encoding="utf-8").replace("ORD-20911", order), encoding="utf-8")
    first = tw.REFUND_RUNS[0]
    monkeypatch.setattr(tw, "REFUND_RUNS", [(*first[:3], order, *first[4:]), *tw.REFUND_RUNS[1:]])
    home = tmp_path / "home"
    s = Settings(home=home, host="127.0.0.1", port=7341, capture_url="http://capture", capture_key="k", notify=False)
    rt = build_runtime(s, clock=lambda: NOW, capture=fixture_capture(now=NOW, extra=(week,)))
    rt.ingest_now()
    rt.agents.run_now("manual", driver=tw.ScriptedDriver(rt))
    assert rt.agents.wait(30)["state"] == "complete"
    [w] = rt.catalog.workflows()
    rt.drafts.recorded = {w["title"]: {"skill": {"name": "refund", "description": "Refunds.", "instructions": f"Refund {order} first."}}}
    rt.drafts.generate("skill", w, "sonnet")

    def files() -> list[Path]:
        return sorted(p for p in home.rglob("*") if p.is_file())

    forms = marker_forms()
    before = residue(files(), forms)
    assert any(Path(f).name.startswith("memory.sqlite") for f in before) and any("/workflows/" in f for f in before), before

    rt.forget(tw.at(-4, "00:00:00"), tw.at(-4, "23:59:59"))  # nothing closed or restarted first
    left = residue(files(), forms)
    index = {f: v for f, v in left.items() if Path(f).name.startswith("memory.sqlite")}
    assert index == {}
    others = {str(Path(f).relative_to(home)): v for f, v in left.items() if f not in index}
    assert others == {}, f"stores outside the index kept the marker after Forget: {others}"
