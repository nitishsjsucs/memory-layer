"""GET /v1/events: memoryd's change signals as server-sent events for the console, through the real Starlette app.

In order, resumed without loss after a reconnect (Last-Event-ID), refused without the console token, a heartbeat on a
quiet stream, the subscription dropped when the client goes away, and nothing on the wire the bus did not publish.
"""

import json
import signal
import time

import pytest
from starlette.testclient import TestClient

from memoryd import event_stream
from memoryd.config import Settings
from memoryd.events import _FORBIDDEN
from memoryd.runtime import build_runtime
from memoryd.server import build_app

from .conftest import NOW, fixture_capture

CONSOLE = "mlc_test_console_token"


@pytest.fixture
def live(tmp_path, monkeypatch):
    monkeypatch.delenv("MEMORYLAYER_POLICY", raising=False)
    monkeypatch.setattr(event_stream, "HEARTBEAT_S", 0.3)
    monkeypatch.setattr(event_stream, "WAIT_S", 0.05)
    s = Settings(home=tmp_path, host="127.0.0.1", port=7341, capture_url="http://capture", capture_key="k", notify=False)
    rt = build_runtime(s, clock=lambda: NOW, capture=fixture_capture())
    rt.ingest_now()
    client = TestClient(build_app(rt, CONSOLE), base_url="http://127.0.0.1:7341")
    client.headers["Authorization"] = f"Bearer {CONSOLE}"
    return client, rt


class Frames:
    """Reads one server-sent-events stream frame by frame (a frame ends at a blank line)."""

    def __init__(self, response):
        self.lines = response.iter_lines()

    def next(self, timeout: float = 5.0) -> dict:
        frame: dict = {}
        t0 = time.monotonic()
        for line in self.lines:
            if time.monotonic() - t0 > timeout:
                raise TimeoutError(frame)
            if line == "":
                if frame:
                    return frame
                continue
            if line.startswith(":"):
                frame.setdefault("comments", []).append(line[1:].strip())
                continue
            k, _, v = line.partition(":")
            frame[k] = v[1:] if v.startswith(" ") else v
        raise EOFError(frame)

    def event(self, timeout: float = 5.0) -> dict:
        """The next frame that is an event (skipping the retry hint and keep-alive comments), data parsed."""
        t0 = time.monotonic()
        while True:
            f = self.next(timeout)
            if "event" in f:
                return {**f, "data": json.loads(f["data"])}
            if time.monotonic() - t0 > timeout:
                raise TimeoutError(f)


def stream(client, last_event_id: str | None = None):
    return client.stream("GET", "/v1/events", headers={"Last-Event-ID": last_event_id} if last_event_id else {})


def test_events_arrive_in_order_as_published(live):
    c, rt = live
    bus, boot = rt.events, event_stream.boot_of(rt.events)
    with stream(c) as r:
        assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream")
        assert r.headers["cache-control"].startswith("no-cache")
        f = Frames(r)
        assert f.next() == {"retry": "2000"}
        hello = f.event()
        assert hello["event"] == "hello" and hello["data"] == {"resumed": False, "heartbeat_s": 0.3}
        assert hello["id"] == f"{boot}.{bus.last_seq()}"
        sent = [bus.publish("ingest", added=3), bus.publish("catalog", revision=7)]
        rt.ledger.pause.pause(NOW, 15)  # a real change: the pause switch publishes its own event
        sent.append(bus.publish("routine", routine="workflow_agents", state="running"))
        got = [f.event() for _ in range(4)]
        assert [g["event"] for g in got] == ["ingest", "catalog", "pause", "routine"]
        seqs = [g["data"]["seq"] for g in got]
        assert seqs == sorted(seqs) and seqs == list(range(seqs[0], seqs[0] + 4))
        assert [g["id"] for g in got] == [f"{boot}.{s}" for s in seqs]
        assert [got[i]["data"] for i in (0, 1, 3)] == sent


def test_a_reconnect_resumes_without_loss(live):
    c, rt = live
    bus, boot = rt.events, event_stream.boot_of(rt.events)
    with stream(c) as r:
        f = Frames(r)
        f.event()
        bus.publish("ingest", added=1)
        last = f.event()["id"]
    assert not bus._subs, "the subscription is dropped when the client goes away"
    missed = [bus.publish("consent", id="c_1", status="pending"), bus.publish("ingest", added=2),
              bus.publish("pause", paused=False)]
    with stream(c, last) as r:
        f = Frames(r)
        hello = f.event()
        assert hello["data"]["resumed"] is True and hello["id"] == last
        assert [f.event()["data"] for _ in missed] == missed  # nothing lost, nothing repeated, in order
        live_one = bus.publish("forget")
        assert f.event()["data"] == live_one
        last = f"{boot}.{live_one['seq']}"
    # an id from an earlier memoryd run is never taken as a position: start over, nothing replayed
    with stream(c, "0badc0de.3") as r:
        f = Frames(r)
        hello = f.event()
        assert hello["data"]["resumed"] is False and hello["id"] == f"{boot}.{bus.last_seq()}"
        fresh = bus.publish("ingest", added=4)
        assert f.event()["data"] == fresh
    # more missed than the bus keeps: start over rather than pretend nothing was lost
    for i in range(600):
        bus.publish("ingest", added=i)
    with stream(c, last) as r:
        f = Frames(r)
        hello = f.event()
        assert hello["data"]["resumed"] is False and hello["id"] == f"{boot}.{bus.last_seq()}"
        fresh = bus.publish("catalog", revision=9)
        assert f.event()["data"] == fresh
    assert not bus._subs


def test_the_stream_needs_the_console_token(live):
    c, rt = live
    anon = TestClient(c.app, base_url="http://127.0.0.1:7341")
    agent = rt.clients.mint("cursor")
    for headers in ({}, {"Authorization": "Bearer mlc_wrong"}, {"Authorization": f"Bearer {agent}"}, {"Authorization": CONSOLE}):
        r = anon.get("/v1/events", headers=headers)
        assert r.status_code == 401 and r.json() == {"error": "unauthorized"}
    assert not rt.events._subs


def test_a_quiet_stream_sends_a_heartbeat(live):
    c, _ = live
    with stream(c) as r:
        f = Frames(r)
        f.event()
        t0 = time.monotonic()
        beat = f.next(timeout=3)
        assert beat == {"comments": ["keep-alive"]} and time.monotonic() - t0 < 2


def test_streams_end_when_the_server_shuts_down(live):
    """uvicorn waits for open responses before it exits: a stream that never ended would keep memoryd from stopping."""
    c, rt = live

    class Server:  # what uvicorn installs as its SIGINT/SIGTERM handler: a bound `handle_exit` that sets `should_exit`
        should_exit = False

        def handle_exit(self, sig, frame):
            self.should_exit = True

    srv = Server()
    before = signal.signal(signal.SIGINT, srv.handle_exit)
    try:
        with stream(c) as r:
            f = Frames(r)
            f.event()
            srv.should_exit = True
            t0 = time.monotonic()
            with pytest.raises(EOFError):
                while True:
                    f.next(timeout=3)
            assert time.monotonic() - t0 < 2
        assert not rt.events._subs
    finally:
        signal.signal(signal.SIGINT, before)


def test_the_route_adds_nothing_to_what_the_bus_published(live):
    """Real changes (an agent's search, a consent request and its approval, pause, Forget, ingest): every event on the
    wire is the bus event exactly as published, and no event or hello carries a content key."""
    c, rt = live
    published = []
    original = rt.events.publish

    def spy(kind, **data):
        ev = original(kind, **data)
        published.append(ev)
        return ev

    rt.events.publish = spy
    with stream(c) as r:
        f = Frames(r)
        hello = f.event()
        assert set(hello["data"]) == {"resumed", "heartbeat_s"}
        tok = rt.clients.mint("claude_desktop")
        rt.gate.search_memory(rt.clients.mint("cursor"), "coding_help", "webhook signature")
        pending = rt.gate.search_memory(tok, "coding_help", "webhook deploy failed")
        c.post(f"/v1/consent/{pending['consent_id']}/approve", json={"duration": "1h"})
        c.post("/v1/pause", json={"minutes": 5})
        c.post("/v1/resume")
        c.post("/v1/forget", json={"last_minutes": 30})
        c.post("/v1/ingest")
        assert len(published) >= 8
        got = [f.event() for _ in published]
    assert [g["data"] for g in got] == published
    assert {g["event"] for g in got} >= {"receipt", "consent", "pause", "forget"}
    for g in got:
        assert g["event"] == g["data"]["kind"] and not (_FORBIDDEN & set(g["data"])), g
        assert "webhook" not in json.dumps(g)  # the agents' queries never reach the wire
