from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from starlette.testclient import TestClient

from memoryd.capture import CaptureClient
from memoryd.clients import ClientRegistry
from memoryd.config import REPO_ROOT
from memoryd.fixture_capture import build_fixture_app
from memoryd.gate import Gate
from memoryd.index import MemoryIndex
from memoryd.ingest import Ingestor
from memoryd.ledger import Ledger
from memoryd.policy import load_policy
from memoryd.retrieval import CapturePostFilter, IndexRetriever

KEY = "cap_test_key"
POLICY = REPO_ROOT / "policy" / "policy.yaml"
# 16:30 local today: after the fixture's last moment (15:01), so the whole sample day is in the past.
NOW = datetime.now().astimezone().replace(hour=16, minute=30, second=0, microsecond=0).astimezone(timezone.utc)


class SpyCapture(CaptureClient):
    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.calls = 0

    def search(self, *a, **kw):
        self.calls += 1
        return super().search(*a, **kw)


def fixture_capture(fixture=None, now=NOW, extra=()) -> SpyCapture:
    kw = {"fixture": fixture} if fixture else {}
    app = build_fixture_app(KEY, now=now, extra=extra, **kw)
    return SpyCapture("http://capture", KEY, http=TestClient(app, base_url="http://capture"))


@pytest.fixture
def capture():
    return fixture_capture()


def make_env(tmp_path, capture, mode: str) -> dict:
    reg = ClientRegistry(tmp_path / "clients.json")
    tokens = {"cursor": reg.mint("cursor"), "claude_desktop": reg.mint("claude_desktop")}
    policy = {"p": load_policy(POLICY)}
    clock = {"now": NOW}
    ledger = Ledger(tmp_path / "ledger.sqlite")
    index = MemoryIndex(tmp_path / "memory.sqlite")
    ingestor = Ingestor(capture, index, lambda: policy["p"], clock=lambda: clock["now"])
    if mode == "index":
        ingestor.run_once()
        retriever = IndexRetriever(index)
    else:
        retriever = CapturePostFilter(capture)
    gate = Gate(policy=lambda: policy["p"], clients=reg, retriever=retriever, ledger=ledger, clock=lambda: clock["now"],
                index=index if mode == "index" else None)
    return {"gate": gate, "tokens": tokens, "reg": reg, "capture": capture, "clock": clock, "tmp": tmp_path, "mode": mode,
            "ledger": ledger, "index": index, "ingestor": ingestor, "policy": policy,
            "later": lambda h: clock.update(now=NOW + timedelta(hours=h))}


@pytest.fixture(params=["index", "capture"])
def env(request, tmp_path, capture):
    """The same gate behaviour must hold for the Phase 1 index and the Phase 0 post-filter baseline."""
    return make_env(tmp_path, capture, request.param)


@pytest.fixture
def ienv(tmp_path, capture):
    """Index mode only (consent, pause and lens tests)."""
    return make_env(tmp_path, capture, "index")
