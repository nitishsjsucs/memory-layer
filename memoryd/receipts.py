"""Receipts: an append-only, hash-chained table in ledger.sqlite, one row per agent request.

Each receipt stores references and counts, never the released text or the query text (only its SHA-256).
`body` is the canonical JSON of the receipt without its hashes; record_hash = sha256(prev_hash + body).
A few fields are copied into columns for filtering; verification checks those against the body too.
Editing, deleting or reordering any row breaks verification from that row on.

Known limit: the chain cannot by itself show that the newest rows were cut off. Anchoring the head hash
somewhere else (the console shows it; Phase 2 can sign it) closes that gap.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

from .db import Database

GENESIS = "0" * 64
INDEXED = ("ts", "client_id", "tool", "purpose", "decision", "reason")

SCHEMA = """
CREATE TABLE IF NOT EXISTS receipts(
  seq         INTEGER PRIMARY KEY,
  ts          TEXT,
  client_id   TEXT,
  tool        TEXT,
  purpose     TEXT,
  decision    TEXT,
  reason      TEXT,
  body        TEXT NOT NULL,
  prev_hash   TEXT NOT NULL,
  record_hash TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS receipts_client ON receipts(client_id, seq);
"""


def canonical(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _hash(prev: str, body_text: str) -> str:
    return hashlib.sha256((prev + body_text).encode("utf-8")).hexdigest()


@dataclass
class Verification:
    ok: bool
    count: int
    first_bad_seq: int | None = None
    detail: str = ""
    head: str = GENESIS


class ReceiptStore:
    def __init__(self, db: Database):
        self.db = db
        self.on_append = None  # told of each receipt once it is written (memoryd's runtime: a `receipt` event)

    def append(self, body: dict) -> dict:
        """Append a receipt and return it with seq, prev_hash and record_hash filled in."""
        with self.db.tx(immediate=True) as c:  # read the tail and append under one write lock
            row = c.execute("SELECT seq, record_hash FROM receipts ORDER BY seq DESC LIMIT 1").fetchone()
            seq, prev = (row[0], row[1]) if row else (0, GENESIS)
            record = {**body, "seq": seq + 1}
            text = canonical(record)
            h = _hash(prev, text)
            c.execute(
                "INSERT INTO receipts(seq, ts, client_id, tool, purpose, decision, reason, body, prev_hash, record_hash) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (seq + 1, *(record.get(k) for k in INDEXED), text, prev, h),
            )
        out = {**record, "prev_hash": prev, "record_hash": h}
        if self.on_append is not None:
            try:
                self.on_append(out)
            except Exception:  # a listener never changes what was written
                pass
        return out

    @staticmethod
    def _row(r) -> dict:
        return {**json.loads(r["body"]), "prev_hash": r["prev_hash"], "record_hash": r["record_hash"]}

    def read(self, limit: int | None = None, *, client_id: str | None = None, decision: str | None = None, newest_first: bool = False) -> list[dict]:
        where, params = [], []
        if client_id:
            where.append("client_id = ?")
            params.append(client_id)
        if decision:
            where.append("decision = ?")
            params.append(decision)
        cond = ("WHERE " + " AND ".join(where)) if where else ""
        sql = f"SELECT body, prev_hash, record_hash FROM receipts {cond} ORDER BY seq DESC"
        if limit:
            sql += f" LIMIT {int(limit)}"
        rows = [self._row(r) for r in self.db.conn().execute(sql, params)]
        return rows if newest_first else rows[::-1]

    def get(self, seq: int) -> dict | None:
        r = self.db.conn().execute("SELECT body, prev_hash, record_hash FROM receipts WHERE seq = ?", (seq,)).fetchone()
        return self._row(r) if r else None

    def count(self) -> int:
        return self.db.conn().execute("SELECT count(*) FROM receipts").fetchone()[0]

    def last_for(self, client_id: str) -> dict | None:
        r = self.db.conn().execute("SELECT body, prev_hash, record_hash FROM receipts WHERE client_id = ? ORDER BY seq DESC LIMIT 1", (client_id,)).fetchone()
        return self._row(r) if r else None

    def verify(self) -> Verification:
        prev, n = GENESIS, 0
        for r in self.db.conn().execute("SELECT * FROM receipts ORDER BY seq"):
            seq = r["seq"]
            if seq != n + 1:
                return Verification(False, n, seq, f"expected receipt #{n + 1}, found #{seq}: a receipt is missing or out of order", prev)
            if r["prev_hash"] != prev:
                return Verification(False, n, seq, "prev_hash does not match the previous receipt", prev)
            if _hash(prev, r["body"]) != r["record_hash"]:
                return Verification(False, n, seq, "record_hash does not match the receipt's content", prev)
            try:
                body = json.loads(r["body"])
            except json.JSONDecodeError:
                return Verification(False, n, seq, "body is not valid JSON", prev)
            if body.get("seq") != seq or any(body.get(k) != r[k] for k in INDEXED):
                return Verification(False, n, seq, "indexed columns do not match the receipt's content", prev)
            prev, n = r["record_hash"], n + 1
        return Verification(True, n, None, "", prev)

    def export_jsonl(self, path: Path) -> int:
        rows = self.read()
        path.write_text("".join(canonical(r) + "\n" for r in rows), encoding="utf-8")
        return len(rows)
