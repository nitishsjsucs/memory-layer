"""The event bus: memoryd tells the console that something changed, so the console does not have to keep asking.

Events are signals, never content. An event names what changed (a kind and a few ids or counts) and the console then
reads the details through the normal Control API, which is where masking, scope and receipts live. Nothing that
came out of memory (text, window titles, queries, draft titles) may be put in an event.

Kinds in use (add new ones here, in one place):
  ingest      new moments were added                      {added}
  receipt     a receipt was written                       {receipt_seq, client_id, tool, decision}
  consent     a consent request was created or decided    {id, status}
  pause       the pause switch changed                    {paused}
  forget      a range was forgotten                       {}
  catalog     the workflow catalog changed                {revision}
  routine     one of memoryd's own agents changed state   {routine, state}
  assistant   the owner's assistant produced output       {chat_id}
  team        the team library, a roster, the owner's     {space, change: library|roster|shared|suggestions|projects|drafts,
              shared items, the team learning agent's      added?, updated?, removed?}
              suggestions, the owner's projects or the
              project agent's drafts changed
  policy      the policy file became invalid (memoryd is   {valid}
              locked), valid again, or changed; the
              console reads /v1/status for why
"""

from __future__ import annotations

import itertools
import queue
import threading
import time
from collections import deque

KINDS = frozenset({"ingest", "receipt", "consent", "pause", "forget", "catalog", "routine", "assistant", "team", "policy"})
_FORBIDDEN = frozenset({"text", "quote", "query", "window", "url", "title", "label", "detail", "note"})


class EventBus:
    """Thread-safe publish and subscribe with a short replay buffer, so a reconnecting console misses nothing recent."""

    def __init__(self, keep: int = 500):
        self._lock = threading.Lock()
        self._seq = itertools.count(1)
        self._recent: deque = deque(maxlen=keep)
        self._subs: set[queue.Queue] = set()

    def publish(self, kind: str, **data) -> dict:
        if kind not in KINDS:
            raise ValueError(f"unknown event kind {kind!r}: add it to memoryd/events.py")
        bad = _FORBIDDEN & data.keys()
        if bad:
            raise ValueError(f"events carry no content; remove {sorted(bad)}")
        with self._lock:
            ev = {"seq": next(self._seq), "kind": kind, "at": time.time(), **data}
            self._recent.append(ev)
            subs = list(self._subs)
        for q in subs:
            try:
                q.put_nowait(ev)
            except queue.Full:  # a stalled listener loses events; it resyncs by reloading on reconnect
                pass
        return ev

    def subscribe(self, after: int = 0, maxsize: int = 1000) -> queue.Queue:
        """A queue of events newer than `after` (0: only new ones). Call unsubscribe when the listener goes away."""
        q: queue.Queue = queue.Queue(maxsize=maxsize)
        with self._lock:
            if after:
                for ev in self._recent:
                    if ev["seq"] > after:
                        q.put_nowait(ev)
            self._subs.add(q)
        return q

    def unsubscribe(self, q: queue.Queue) -> None:
        with self._lock:
            self._subs.discard(q)

    def last_seq(self) -> int:
        with self._lock:
            return self._recent[-1]["seq"] if self._recent else 0
