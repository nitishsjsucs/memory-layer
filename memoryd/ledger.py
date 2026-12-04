"""ledger.sqlite: receipts, consent and the pause switch, kept apart from memory.sqlite.

The index can be wiped and rebuilt from the capture service at any time; the ledger is the audit trail
and the user's decisions, so it lives in its own file.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from . import consent as _consent
from . import receipts as _receipts
from .db import Database, from_us, iso, to_us

STATE_SCHEMA = """
CREATE TABLE IF NOT EXISTS state(key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""
FOREVER = -1


class PauseState:
    """Pause stops agent access (requests are denied with reason `paused`), ingestion, and the capture service's
    recording (memoryd's runtime pauses and resumes it to match). Optional expiry."""

    def __init__(self, db: Database):
        self.db = db
        self.on_change = None  # told when the owner pauses or resumes (memoryd's runtime: a `pause` event)

    def _tell(self, paused: bool) -> None:
        if self.on_change is not None:
            try:
                self.on_change(paused)
            except Exception:  # a listener never changes the switch
                pass

    def _get(self) -> int:
        r = self.db.conn().execute("SELECT value FROM state WHERE key = 'paused_until'").fetchone()
        return int(r[0]) if r else 0

    def _set(self, v: int) -> None:
        self.db.conn().execute("INSERT INTO state(key, value) VALUES ('paused_until', ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value", (str(v),))

    def pause(self, now: datetime, minutes: int | None = None) -> dict:
        self._set(FOREVER if minutes is None else to_us(now + timedelta(minutes=minutes)))
        self._tell(True)
        return self.status(now)

    def resume(self) -> dict:
        self._set(0)
        self._tell(False)
        return {"paused": False, "paused_until": None}

    def is_paused(self, now: datetime) -> bool:
        v = self._get()
        return v == FOREVER or v > to_us(now)

    def capture_paused(self) -> bool:
        """True while memoryd has the capture service's recording paused (so only memoryd resumes it)."""
        r = self.db.conn().execute("SELECT value FROM state WHERE key = 'capture_paused'").fetchone()
        return bool(r and r[0] == "1")

    def set_capture_paused(self, value: bool) -> None:
        self.db.conn().execute("INSERT INTO state(key, value) VALUES ('capture_paused', ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value", ("1" if value else "0",))

    def status(self, now: datetime) -> dict:
        v = self._get()
        if v == FOREVER:
            return {"paused": True, "paused_until": None}
        if v > to_us(now):
            return {"paused": True, "paused_until": iso(from_us(v))}
        return {"paused": False, "paused_until": None}


class Ledger:
    def __init__(self, path):
        # FULL: a receipt is on disk before the answer it records goes out, even if the power fails right after.
        self.db = Database(path, _receipts.SCHEMA + _consent.SCHEMA + STATE_SCHEMA, synchronous="FULL")
        self.receipts = _receipts.ReceiptStore(self.db)
        self.consent = _consent.ConsentQueue(self.db)
        self.pause = PauseState(self.db)
