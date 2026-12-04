"""The console's event stream: memoryd's change signals (memoryd/events.py) as server-sent events, as they are published.

`GET /v1/events` (console token only). One connection per console window. Wire format (text/event-stream):

    retry: 2000

    id: 3f9a1c2b.41
    event: hello
    data: {"resumed": false, "heartbeat_s": 15}

    id: 3f9a1c2b.42
    event: receipt
    data: {"seq": 42, "kind": "receipt", "at": 1764806400.12, "receipt_seq": 117, "client_id": "cursor", ...}

    : keep-alive

- Every event's `data` is the bus event exactly as published, and the route adds nothing to it, so it carries no
  content: the bus itself refuses content keys. The console reads what changed through the normal Control API.
- An event's id is `<boot>.<seq>`: `boot` changes whenever memoryd starts, `seq` is the bus's own sequence number.
- `hello` opens every connection. Its id is the position the stream starts from. `resumed: true` means every event
  after the client's `Last-Event-ID` follows, none lost (the bus keeps the last 500); `false` means the client must
  treat everything as stale once (a first connection, memoryd restarted, or more was missed than the bus keeps).
- A comment line (`: keep-alive`) is sent after `heartbeat_s` seconds without an event, so a dead connection is
  noticed by the client (no bytes for a few heartbeats) and by the server (the write fails).
- When the client goes away the subscription is dropped at once. When memoryd shuts down, every stream ends within
  `WAIT_S` (uvicorn waits for open responses before it exits, and this one would otherwise never end), and the
  client reconnects with its last id once memoryd is back.

Authentication. A browser's EventSource cannot set an Authorization header, and the console token must never sit in a
URL (URLs end up in logs, history and caches). So the console reads the stream with fetch and a stream reader, which sends
the same `Authorization: Bearer <console token>` header as every other Control API call (the Tauri shell adds it; in the
browser the dev proxy adds it) and its own `Last-Event-ID` header on reconnect. No second credential (such as a ticket)
exists to leak, expire or be replayed.
"""

from __future__ import annotations

import hmac
import json
import queue
import secrets
import signal
import time
import weakref
from typing import Callable

import anyio
from starlette.requests import Request
from starlette.responses import JSONResponse, StreamingResponse

from .control import bearer
from .events import EventBus

PATH = "/v1/events"
HEARTBEAT_S = 15.0
WAIT_S = 1.0  # longest one wait for the bus holds a worker thread before the stream looks again
RETRY_MS = 2000
MAX_STREAMS = 16  # a console has a window or two; more is a bug, and must not take the Control API's threads

_boots: "weakref.WeakKeyDictionary[EventBus, str]" = weakref.WeakKeyDictionary()


def boot_of(bus: EventBus) -> str:
    """This bus's boot id: new for every memoryd start, so an id from an earlier run is never taken as a position."""
    b = _boots.get(bus)
    if b is None:
        b = _boots[bus] = secrets.token_hex(4)
    return b


def server_stopping() -> Callable[[], bool]:
    """Whether the server is shutting down. uvicorn handles SIGINT and SIGTERM with its own `handle_exit`, which sets
    `should_exit`; read it (never patch it) through the handler it installed. Elsewhere (tests, other servers) never."""
    srv = getattr(signal.getsignal(signal.SIGINT), "__self__", None)
    if srv is None or not hasattr(srv, "should_exit"):
        return lambda: False
    return lambda: bool(srv.should_exit)


def frame(event: str, data: dict, id_: str | None = None) -> str:
    head = f"id: {id_}\n" if id_ else ""
    return f"{head}event: {event}\ndata: {json.dumps(data, separators=(',', ':'))}\n\n"


def position(last_event_id: str | None, boot: str) -> int:
    """The bus seq a Last-Event-ID names, or 0 when it names none on this bus (absent, malformed, an earlier run)."""
    b, _, seq = (last_event_id or "").strip().partition(".")
    return int(seq) if b == boot and seq.isdigit() else 0


def open_subscription(bus: EventBus, last_event_id: str | None) -> tuple[queue.Queue, int, bool, list[dict]]:
    """Subscribe from the client's position. Returns the queue, the position the stream starts from, whether nothing
    since the client's last event was lost, and the events to send first (the replay; empty when not resumed)."""
    after = position(last_event_id, boot_of(bus))
    if after and after <= bus.last_seq():
        q = bus.subscribe(after=after)
        first = _drain(q)
        if not first or first[0]["seq"] == after + 1:  # the buffer reaches back to the client's last event
            return q, after, True, first
        bus.unsubscribe(q)
    start = bus.last_seq()
    # Replay whatever was published after reading `start`, so nothing falls in between. Seqs start at 1, so -1 means
    # "everything held" (0 would mean "only new ones"), which on an empty bus is exactly what came in between.
    q = bus.subscribe(after=start or -1)
    return q, start, False, _drain(q)


def _drain(q: queue.Queue) -> list[dict]:
    out = []
    while True:
        try:
            out.append(q.get_nowait())
        except queue.Empty:
            return out


class EventStream(StreamingResponse):
    """A streaming response that always watches for the client going away (whatever ASGI version the server speaks),
    and drops the subscription the moment the response ends, however it ends."""

    def __init__(self, content, on_close, headers: dict):
        super().__init__(content, media_type="text/event-stream", headers=headers)
        self.on_close = on_close

    async def __call__(self, scope, receive, send):
        try:
            async with anyio.create_task_group() as tg:
                async def stream() -> None:
                    try:
                        await self.stream_response(send)
                    except OSError:  # the client went away mid-write
                        pass
                    tg.cancel_scope.cancel()

                tg.start_soon(stream)
                await self.listen_for_disconnect(receive)
                tg.cancel_scope.cancel()
        finally:
            await self.body_iterator.aclose()
            self.on_close()


def register_events(mcp, rt, console_token: str) -> None:
    """GET /v1/events on memoryd's Control API (see the module docstring)."""
    bus: EventBus = rt.events
    state = {"open": 0, "limiter": None}

    async def wait(q: queue.Queue, timeout: float) -> dict | None:
        if state["limiter"] is None:  # made inside the event loop; its own, so waiting streams never take the API's threads
            state["limiter"] = anyio.CapacityLimiter(MAX_STREAMS)

        def get():
            try:
                return q.get(timeout=timeout)
            except queue.Empty:
                return None

        return await anyio.to_thread.run_sync(get, limiter=state["limiter"], abandon_on_cancel=True)

    async def handler(request: Request):
        tok = bearer(request.headers)
        if not (tok and hmac.compare_digest(tok, console_token)):
            return JSONResponse({"error": "unauthorized"}, status_code=401)
        if state["open"] >= MAX_STREAMS:
            return JSONResponse({"error": "too many event streams open"}, status_code=429)
        boot = boot_of(bus)
        q, start, resumed, first = open_subscription(bus, request.headers.get("last-event-id"))
        state["open"] += 1
        closed = {"done": False}

        def close() -> None:
            if not closed["done"]:
                closed["done"] = True
                bus.unsubscribe(q)
                state["open"] -= 1

        heartbeat = float(HEARTBEAT_S)
        stopping = server_stopping()

        async def body():
            yield f"retry: {RETRY_MS}\n\n"
            yield frame("hello", {"resumed": resumed, "heartbeat_s": heartbeat}, f"{boot}.{start}")
            for ev in first:
                yield frame(ev["kind"], ev, f"{boot}.{ev['seq']}")
            quiet = time.monotonic()
            while not stopping():
                ev = await wait(q, min(WAIT_S, heartbeat))
                if ev is not None:
                    yield frame(ev["kind"], ev, f"{boot}.{ev['seq']}")
                    quiet = time.monotonic()
                elif time.monotonic() - quiet >= heartbeat:
                    yield ": keep-alive\n\n"
                    quiet = time.monotonic()

        return EventStream(body(), close, {"Cache-Control": "no-cache, no-store", "X-Accel-Buffering": "no"})

    mcp.custom_route(PATH, methods=["GET"])(handler)
