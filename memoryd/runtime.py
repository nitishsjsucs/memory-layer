"""Wires the pieces together: policy (hot-reloaded), agent registry, index, ledger, capture client, ingestor, gate, sampler."""

from __future__ import annotations

import subprocess
import sys
import threading
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from .capture import CaptureClient, CaptureControl, CaptureError
from .clients import ClientRegistry
from .gate import Gate
from .index import MemoryIndex
from .ingest import Ingestor
from .ledger import Ledger
from .policy import Policy, load_policy
from .retrieval import CapturePostFilter, IndexRetriever
from .sampler import Sampler


def policy_loader(path: Path) -> Callable[[], Policy]:
    cache: dict = {}
    lock = threading.Lock()

    def get() -> Policy:
        mtime = path.stat().st_mtime
        with lock:
            if cache.get("mtime") != mtime:  # hot reload when policy.yaml changes
                cache["policy"], cache["mtime"] = load_policy(path), mtime
            return cache["policy"]

    get()  # fail fast on an invalid policy
    return get


def macos_notifier(clients: ClientRegistry, policy: Callable[[], Policy]) -> Callable[[dict], None]:
    """Out-of-band consent prompt: a macOS notification pointing the user at the console."""

    def notify(c: dict) -> None:
        name = clients.list().get(c["client_id"], {}).get("display_name", c["client_id"])
        purpose = policy().purposes.get(c["purpose"]) or c["purpose"]
        msg = f"{name} is asking for: {purpose}. Open Memory Layer to allow or deny."
        # The message is passed as an argument, never spliced into the script.
        subprocess.Popen(["osascript", "-e", "on run argv", "-e", 'display notification (item 1 of argv) with title "Memory Layer"', "-e", "end run", msg],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    return notify


@dataclass
class Runtime:
    settings: object
    policy: Callable[[], Policy]
    clients: ClientRegistry
    index: MemoryIndex
    ledger: Ledger
    capture: CaptureClient
    ingestor: Ingestor
    gate: Gate
    sampler: Sampler
    clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc)
    _stop: threading.Event = field(default_factory=threading.Event)
    _ingest_lock: threading.Lock = field(default_factory=threading.Lock)
    last_ingest: dict | None = None
    capture_error: str | None = None
    capture_control_error: str | None = None
    recording: dict | None = None
    _control_lock: threading.Lock = field(default_factory=threading.Lock)

    def reconcile_capture(self) -> dict:
        """Make the capture service's recording match the pause switch.

        Paused: stop the screen and audio whenever anything is still recording (also after the capture service was
        restarted). Not paused: resume only what memoryd itself paused, never something the user stopped elsewhere.
        """
        control = CaptureControl(self.capture)
        with self._control_lock:
            want_paused = self.ledger.pause.is_paused(self.clock())
            try:
                rec = control.recording()
                if want_paused and (rec["screen"] or rec["audio"]):
                    control.pause()
                    self.ledger.pause.set_capture_paused(True)
                    rec = control.recording()
                elif not want_paused and self.ledger.pause.capture_paused():
                    control.resume()
                    self.ledger.pause.set_capture_paused(False)
                    rec = control.recording()
                self.capture_control_error = None
                self.recording = rec
            except CaptureError as e:
                self.capture_control_error = str(e)
                self.recording = None
            return {"recording": self.recording, "error": self.capture_control_error}

    def forget(self, start: datetime, end: datetime) -> dict:
        """Delete [start, end] everywhere: memory.sqlite (moments, chunks, vectors) and the capture service's raw data.

        The index side runs first and records the range as forgotten, so even if the capture service is down or refuses,
        nothing from the range is ingested again. Leaves one receipt (an owner action: range and counts, no content).
        """
        from .db import iso

        if start >= end:
            raise ValueError("from must be before to")
        with self._ingest_lock:
            idx = self.index.delete_range(start, end)
            try:
                cap = CaptureControl(self.capture).delete_range(start, end)
                cap_summary = {k: v for k, v in cap.items() if isinstance(v, int) and v}
                cap_error = None
            except CaptureError as e:
                cap_summary, cap_error = None, str(e)
        rec = self.ledger.receipts.append({
            "ts": iso(self.clock()), "tool": "forget", "client_id": "owner", "decision": "allow", "reason": "owner_forget",
            "range": {"from": iso(start), "to": iso(end)}, "released": [],
            "deleted": {"index": idx, "capture": cap_summary, "capture_error": cap_error},
        })
        return {"from": iso(start), "to": iso(end), "index": idx, "capture": cap_summary, "capture_error": cap_error, "receipt_id": rec["seq"]}

    def _control_loop(self, interval: float) -> None:
        while True:
            try:
                self.reconcile_capture()
            except Exception as e:  # keep serving; the console shows the error
                self.capture_control_error = f"capture control failed: {e}"
            if self._stop.wait(interval):
                return

    def ingest_now(self) -> dict:
        with self._ingest_lock:
            rep = self.ingestor.run_once().to_dict()
        self.last_ingest = rep
        self.capture_error = "; ".join(rep["errors"]) or None
        return rep

    def _ingest_loop(self, interval: float) -> None:
        while True:
            if not self.ledger.pause.is_paused(self.clock()):
                try:
                    self.ingest_now()
                except Exception as e:  # keep serving; the console shows the error
                    self.capture_error = f"ingest failed: {e}"
            if self._stop.wait(interval):
                return

    def start_background(self) -> None:
        s = self.settings
        if s.retrieval == "index" and s.ingest_interval > 0:
            threading.Thread(target=self._ingest_loop, args=(s.ingest_interval,), name="ingest", daemon=True).start()
        self.sampler.sample()
        threading.Thread(target=self.sampler.run, args=(5.0, self._stop), name="sampler", daemon=True).start()
        threading.Thread(target=self._control_loop, args=(5.0,), name="capture-control", daemon=True).start()

    def stop(self) -> None:
        self._stop.set()


def build_runtime(settings, *, clock: Callable[[], datetime] | None = None, capture: CaptureClient | None = None, notify: bool | None = None) -> Runtime:
    clock = clock or (lambda: datetime.now(timezone.utc))
    policy = policy_loader(settings.policy_path)
    clients = ClientRegistry(settings.clients_path)
    index = MemoryIndex(settings.index_path)
    ledger = Ledger(settings.ledger_path)
    capture = capture or CaptureClient(settings.capture_url, settings.capture_key)
    from .embed import load_embedder

    embedder = load_embedder(getattr(settings, "search", "keyword")) if settings.retrieval == "index" else None
    retriever = IndexRetriever(index, embedder) if settings.retrieval == "index" else CapturePostFilter(capture)
    want_notify = settings.notify if notify is None else notify
    gate = Gate(policy=policy, clients=clients, retriever=retriever, ledger=ledger, clock=clock,
                index=index if settings.retrieval == "index" else None,
                on_consent_request=macos_notifier(clients, policy) if want_notify and sys.platform == "darwin" else None)
    ingestor = Ingestor(capture, index, policy, clock=clock, backfill_hours=settings.backfill_hours, embedder=embedder)
    return Runtime(settings, policy, clients, index, ledger, capture, ingestor, gate, Sampler.for_settings(settings.capture_url), clock)
