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
    assert [s.name for s in rt.stores.all()][:2] == ["index", "workflows"]  # the index records the forgotten range first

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
