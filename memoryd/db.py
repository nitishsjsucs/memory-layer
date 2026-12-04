"""SQLite plumbing shared by the index and the ledger: one connection per thread, WAL, explicit transactions.

Each database states what it needs:
  synchronous    NORMAL can lose the last commits on power failure (fine for the index, which is rebuilt from the
                 capture service); FULL makes a commit durable before it returns (the ledger: a receipt must not be
                 lost after its answer has gone out).
  secure_delete  deleted rows are overwritten with zeros, in table pages and in freed pages, so Forget is true down to
                 the bytes once the WAL is checkpointed (see `checkpoint`).
Files are private: the database is created 0600 before SQLite opens it, because SQLite gives its -wal and -shm files
the database file's mode.
"""

from __future__ import annotations

import os
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .files import FILE_MODE, secure_dir, secure_file

EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
_US = timedelta(microseconds=1)
SIDE_FILES = ("-wal", "-shm", "-journal")
SYNCHRONOUS = ("NORMAL", "FULL", "EXTRA")


def to_us(dt: datetime) -> int:
    """Exact integer microseconds since the epoch (no float rounding), so SQL and Python compare identically."""
    return (dt.astimezone(timezone.utc) - EPOCH) // _US


def from_us(us: int) -> datetime:
    return EPOCH + timedelta(microseconds=us)


def iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def private_db_files(path: Path) -> None:
    """Create the database file 0600 if it is missing and make it and its side files private (fixes old installs)."""
    secure_dir(path.parent)
    fd = os.open(path, os.O_CREAT | os.O_RDWR, FILE_MODE)
    os.close(fd)
    for p in (path, *(Path(f"{path}{sfx}") for sfx in SIDE_FILES)):
        if p.exists():
            secure_file(p)


class Database:
    def __init__(self, path: Path | str, schema: str, on_connect=None, *, synchronous: str = "NORMAL",
                 secure_delete: bool = False):
        if synchronous not in SYNCHRONOUS:
            raise ValueError(f"synchronous must be one of {SYNCHRONOUS}")
        self.path = str(path)
        self.synchronous = synchronous
        self.secure_delete = secure_delete
        self._on_connect = on_connect
        if self.path != ":memory:":
            private_db_files(Path(self.path))
        self._local = threading.local()
        self._conns: list[sqlite3.Connection] = []
        self._lock = threading.Lock()
        self.conn().executescript(schema)

    def conn(self) -> sqlite3.Connection:
        c = getattr(self._local, "conn", None)
        if c is None:
            c = sqlite3.connect(self.path, timeout=10, isolation_level=None, check_same_thread=False)
            c.row_factory = sqlite3.Row
            c.execute("PRAGMA journal_mode=WAL")
            c.execute("PRAGMA foreign_keys=ON")
            c.execute("PRAGMA busy_timeout=10000")
            c.execute(f"PRAGMA synchronous={self.synchronous}")
            if self.secure_delete:  # per connection: every connection that deletes must zero what it deletes
                c.execute("PRAGMA secure_delete=ON")
            if self._on_connect:
                self._on_connect(c)
            self._local.conn = c
            with self._lock:
                self._conns.append(c)
        return c

    @contextmanager
    def tx(self, immediate: bool = False):
        """A transaction; `immediate` takes the write lock up front (used for the receipt chain's read-then-append)."""
        c = self.conn()
        c.execute("BEGIN IMMEDIATE" if immediate else "BEGIN")
        try:
            yield c
        except BaseException:
            c.execute("ROLLBACK")
            raise
        c.execute("COMMIT")

    def checkpoint(self) -> bool:
        """Copy the WAL into the database file and truncate the WAL to zero bytes.

        Until this runs, the WAL still holds the page versions written before a delete. It waits (busy_timeout) for
        readers on an older snapshot; False means a reader held on and the WAL was not truncated, so try again later.
        """
        if self.path == ":memory:":
            return True
        busy, _, _ = self.conn().execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
        return busy == 0

    def close(self) -> None:
        with self._lock:
            for c in self._conns:
                try:
                    c.close()
                except sqlite3.Error:
                    pass
            self._conns.clear()
        self._local = threading.local()
