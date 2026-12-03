"""Agent registry: one bearer token per agent, stored only as a SHA-256 hash."""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
import threading
from datetime import datetime, timezone
from pathlib import Path

_ID = re.compile(r"^[a-z][a-z0-9_]{1,40}$")


def _sha(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class ClientRegistry:
    def __init__(self, path: Path):
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()

    def _load(self) -> dict:
        if not self.path.exists():
            return {"clients": {}}
        return json.loads(self.path.read_text(encoding="utf-8"))

    def _save(self, data: dict) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2, sort_keys=True), encoding="utf-8")
        tmp.chmod(0o600)
        tmp.replace(self.path)

    def mint(self, client_id: str, display_name: str | None = None) -> str:
        """Create or rotate an agent's token. Returns the plaintext token once; only its hash is stored."""
        if not _ID.match(client_id):
            raise ValueError("client id must be lowercase letters, digits and underscores, starting with a letter")
        token = "ml_" + secrets.token_urlsafe(32)
        with self._lock:
            data = self._load()
            data["clients"][client_id] = {
                "display_name": display_name or client_id,
                "token_sha256": _sha(token),
                "status": "active",
                "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            }
            self._save(data)
        return token

    def revoke(self, client_id: str) -> bool:
        with self._lock:
            data = self._load()
            c = data["clients"].get(client_id)
            if not c:
                return False
            c["status"] = "revoked"
            self._save(data)
            return True

    def authenticate(self, token: str | None) -> str | None:
        """Return the agent id for a valid, active token, else None. Compares hashes in constant time."""
        if not token:
            return None
        digest = _sha(token)
        match = None
        for client_id, c in self._load()["clients"].items():
            if hmac.compare_digest(digest, c.get("token_sha256", "")) and c.get("status") == "active":
                match = client_id
        return match

    def list(self) -> dict:
        return {cid: {k: v for k, v in c.items() if k != "token_sha256"} for cid, c in self._load()["clients"].items()}
