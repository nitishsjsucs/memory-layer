"""Consent: out-of-band, purpose-bound, time-limited approvals for agents without a standing grant.

When an agent asks for a requestable purpose it has no grant for, the gate files a request here and the
agent gets `consent_pending` with a retry hint. The user decides in the console (or `memoryd consent`),
never through the agent, so an agent cannot approve its own request. An approval grants the scope the
user was shown (a snapshot of the purpose's `consent_grant`, so later policy edits cannot widen it), for
`once`, `1h`, `today` or `7d`. A denial is remembered for DENY_COOLDOWN so the agent cannot nag.
"""

from __future__ import annotations

import json
import secrets
from datetime import datetime, timedelta, timezone

from .db import Database, from_us, iso, to_us
from .policy import Grant, grant_from_dict

REQUEST_TTL = timedelta(minutes=10)
DENY_COOLDOWN = timedelta(hours=1)
RETRY_AFTER_S = 15
DURATIONS = ("once", "1h", "today", "7d")

SCHEMA = """
CREATE TABLE IF NOT EXISTS consents(
  id                 TEXT PRIMARY KEY,
  client_id          TEXT NOT NULL,
  purpose            TEXT NOT NULL,
  status             TEXT NOT NULL CHECK (status IN ('pending','approved','denied','expired','revoked','used')),
  requested_at       INTEGER NOT NULL,
  request_expires_at INTEGER NOT NULL,
  requests           INTEGER NOT NULL DEFAULT 1,
  decided_at         INTEGER,
  duration           TEXT,
  expires_at         INTEGER,
  uses_left          INTEGER,
  grant_json         TEXT NOT NULL,
  reason             TEXT                    -- the agent's own one-line reason (untrusted text, shown as a quote)
);
CREATE INDEX IF NOT EXISTS consents_lookup ON consents(client_id, purpose, status);
"""


class ConsentError(ValueError):
    pass


def approval_expiry(duration: str, now: datetime) -> datetime:
    if duration in ("once", "1h"):
        return now + timedelta(hours=1)
    if duration == "today":
        local = now.astimezone()
        return (local.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)).astimezone(timezone.utc)
    if duration == "7d":
        return now + timedelta(days=7)
    raise ConsentError(f"duration must be one of {', '.join(DURATIONS)}")


REASON_MAX = 200


def clean_reason(reason: str | None) -> str | None:
    if not reason:
        return None
    text = "".join(ch if ch.isprintable() else " " for ch in reason).strip()
    text = " ".join(text.split())
    return (text[: REASON_MAX - 1] + "…") if len(text) > REASON_MAX else (text or None)


class ConsentQueue:
    def __init__(self, db: Database):
        self.db = db
        self.on_change = None  # told of a request created or a status changed (memoryd's runtime: a `consent` event)
        cols = {r[1] for r in db.conn().execute("PRAGMA table_info(consents)")}
        if "reason" not in cols:  # ledgers created before agents could give a reason
            db.conn().execute("ALTER TABLE consents ADD COLUMN reason TEXT")

    def _tell(self, c: dict | None) -> None:
        if c is not None and self.on_change is not None:
            try:
                self.on_change(c)
            except Exception:  # a listener never changes a decision
                pass

    @staticmethod
    def _out(r) -> dict | None:
        if r is None:
            return None
        return {
            "id": r["id"], "client_id": r["client_id"], "purpose": r["purpose"], "status": r["status"],
            "requested_at": iso(from_us(r["requested_at"])), "request_expires_at": iso(from_us(r["request_expires_at"])),
            "requests": r["requests"], "decided_at": iso(from_us(r["decided_at"])) if r["decided_at"] else None,
            "duration": r["duration"], "expires_at": iso(from_us(r["expires_at"])) if r["expires_at"] else None,
            "uses_left": r["uses_left"], "grant": json.loads(r["grant_json"]), "reason": r["reason"],
        }

    def _expire(self, c, now: datetime) -> None:
        t = to_us(now)
        c.execute("UPDATE consents SET status = 'expired' WHERE status = 'pending' AND request_expires_at <= ?", (t,))
        c.execute("UPDATE consents SET status = 'expired' WHERE status = 'approved' AND expires_at <= ?", (t,))

    def grant_of(self, consent: dict) -> Grant:
        return grant_from_dict(consent["purpose"], consent["grant"])

    # ---------------------------------------------------------------- agent side (called by the gate)
    def active(self, client_id: str, purpose: str, now: datetime) -> dict | None:
        with self.db.tx() as c:
            self._expire(c, now)
            r = c.execute(
                "SELECT * FROM consents WHERE client_id = ? AND purpose = ? AND status = 'approved' "
                "AND (uses_left IS NULL OR uses_left > 0) ORDER BY expires_at DESC LIMIT 1",
                (client_id, purpose),
            ).fetchone()
        return self._out(r)

    def consume(self, consent_id: str) -> bool:
        """Use up one search of a `once` approval. Returns False if none was left (another call got it first)."""
        with self.db.tx(immediate=True) as c:
            r = c.execute("SELECT uses_left FROM consents WHERE id = ? AND status = 'approved'", (consent_id,)).fetchone()
            if r is None:
                return False
            if r[0] is None:
                return True
            if r[0] <= 0:
                return False
            c.execute("UPDATE consents SET uses_left = uses_left - 1, status = CASE WHEN uses_left - 1 <= 0 THEN 'used' ELSE status END WHERE id = ?", (consent_id,))
            used = r[0] - 1 <= 0
        if used:
            self._tell({"id": consent_id, "status": "used"})
        return True

    def recently_denied(self, client_id: str, purpose: str, now: datetime) -> dict | None:
        r = self.db.conn().execute(
            "SELECT * FROM consents WHERE client_id = ? AND purpose = ? AND status = 'denied' AND decided_at > ? ORDER BY decided_at DESC LIMIT 1",
            (client_id, purpose, to_us(now - DENY_COOLDOWN)),
        ).fetchone()
        return self._out(r)

    def request(self, client_id: str, purpose: str, grant: Grant, now: datetime, reason: str | None = None) -> tuple[dict, bool]:
        """File (or re-use) a pending request, with the agent's optional reason. Returns (consent, created)."""
        reason = clean_reason(reason)
        with self.db.tx(immediate=True) as c:
            self._expire(c, now)
            r = c.execute("SELECT * FROM consents WHERE client_id = ? AND purpose = ? AND status = 'pending'", (client_id, purpose)).fetchone()
            if r is not None:
                c.execute("UPDATE consents SET requests = requests + 1, reason = coalesce(?, reason) WHERE id = ?", (reason, r["id"]))
                created, cid = False, r["id"]
            else:
                cid = "c_" + secrets.token_urlsafe(6)
                c.execute(
                    "INSERT INTO consents(id, client_id, purpose, status, requested_at, request_expires_at, grant_json, reason) VALUES (?,?,?,?,?,?,?,?)",
                    (cid, client_id, purpose, "pending", to_us(now), to_us(now + REQUEST_TTL), json.dumps(grant.to_dict(), sort_keys=True), reason),
                )
                created = True
            out = self._out(c.execute("SELECT * FROM consents WHERE id = ?", (cid,)).fetchone())
        if created:
            self._tell(out)
        return out, created

    # ---------------------------------------------------------------- user side (console, CLI)
    def get(self, consent_id: str, now: datetime | None = None) -> dict | None:
        if now is not None:
            with self.db.tx() as c:
                self._expire(c, now)
        return self._out(self.db.conn().execute("SELECT * FROM consents WHERE id = ?", (consent_id,)).fetchone())

    def list(self, status: str | None = "pending", now: datetime | None = None, limit: int = 200) -> list[dict]:
        if now is not None:
            with self.db.tx() as c:
                self._expire(c, now)
        if status and status != "all":
            rows = self.db.conn().execute("SELECT * FROM consents WHERE status = ? ORDER BY requested_at DESC LIMIT ?", (status, limit))
        else:
            rows = self.db.conn().execute("SELECT * FROM consents ORDER BY requested_at DESC LIMIT ?", (limit,))
        return [self._out(r) for r in rows]

    def active_for(self, client_id: str, now: datetime) -> list[dict]:
        with self.db.tx() as c:
            self._expire(c, now)
        rows = self.db.conn().execute(
            "SELECT * FROM consents WHERE client_id = ? AND status = 'approved' AND (uses_left IS NULL OR uses_left > 0) ORDER BY purpose", (client_id,))
        return [self._out(r) for r in rows]

    def _decide(self, consent_id: str, now: datetime, *, frm: tuple[str, ...], sets: str, params: tuple) -> dict:
        with self.db.tx(immediate=True) as c:
            self._expire(c, now)
            r = c.execute("SELECT status FROM consents WHERE id = ?", (consent_id,)).fetchone()
            if r is None:
                raise KeyError(consent_id)
            if r[0] not in frm:
                raise ConsentError(f"consent {consent_id} is {r[0]}")
            c.execute(f"UPDATE consents SET {sets} WHERE id = ?", (*params, consent_id))
            out = self._out(c.execute("SELECT * FROM consents WHERE id = ?", (consent_id,)).fetchone())
        self._tell(out)
        return out

    def approve(self, consent_id: str, duration: str, now: datetime) -> dict:
        exp = approval_expiry(duration, now)
        uses = 1 if duration == "once" else None
        return self._decide(consent_id, now, frm=("pending",), sets="status = 'approved', decided_at = ?, duration = ?, expires_at = ?, uses_left = ?",
                            params=(to_us(now), duration, to_us(exp), uses))

    def grant_standing(self, client_id: str, purpose: str, grant: Grant, now: datetime, duration: str, reason: str | None = None) -> dict:
        """An approval the owner gave in the console for one of Memory Layer's own agents (an automation they approved):
        recorded here like any approval, with the scope snapshot, but with no expiry. It lasts until it is revoked (the
        automation is deleted, or the owner ends its access). Agents cannot reach this: no request leads to it."""
        cid = "c_" + secrets.token_urlsafe(6)
        with self.db.tx(immediate=True) as c:
            c.execute(
                "INSERT INTO consents(id, client_id, purpose, status, requested_at, request_expires_at, decided_at, duration, grant_json, reason) "
                "VALUES (?,?,?,?,?,?,?,?,?,?)",
                (cid, client_id, purpose, "approved", to_us(now), to_us(now), to_us(now), duration,
                 json.dumps(grant.to_dict(), sort_keys=True), clean_reason(reason)),
            )
            out = self._out(c.execute("SELECT * FROM consents WHERE id = ?", (cid,)).fetchone())
        self._tell(out)
        return out

    def deny(self, consent_id: str, now: datetime) -> dict:
        return self._decide(consent_id, now, frm=("pending",), sets="status = 'denied', decided_at = ?", params=(to_us(now),))

    def revoke(self, consent_id: str, now: datetime) -> dict:
        return self._decide(consent_id, now, frm=("approved",), sets="status = 'revoked', expires_at = ?", params=(to_us(now),))
