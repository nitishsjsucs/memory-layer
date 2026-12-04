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

    def mint(self, client_id: str, display_name: str | None = None, tools=None) -> str:
        """Create or rotate an agent's token. Returns the plaintext token once; only its hash is stored.

        `tools` scopes the token to those tool names: memoryd lists and runs only those for it, and refuses anything
        else as a tool it does not list (a routine's run token). Without `tools` the token gets every tool its client
        id may call, as an agent's token always has."""
        if not _ID.match(client_id):
            raise ValueError("client id must be lowercase letters, digits and underscores, starting with a letter")
        token = "ml_" + secrets.token_urlsafe(32)
        entry = {
            "display_name": display_name or client_id,
            "token_sha256": _sha(token),
            "status": "active",
            "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }
        if tools is not None:
            entry["tools"] = sorted(set(tools))
        with self._lock:
            data = self._load()
            data["clients"][client_id] = entry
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

    def remove(self, client_id: str) -> bool:
        """Take a client out of the registry altogether (a deleted automation): no token, no entry. Receipts keep its id."""
        with self._lock:
            data = self._load()
            if data["clients"].pop(client_id, None) is None:
                return False
            self._save(data)
            return True

    def identify(self, token: str | None) -> tuple[str | None, frozenset[str] | None]:
        """The agent id for a valid, active token and the tools it was minted for (None: not scoped), else
        (None, None). Compares hashes in constant time."""
        if not token:
            return None, None
        digest = _sha(token)
        match: tuple[str | None, frozenset[str] | None] = (None, None)
        for client_id, c in self._load()["clients"].items():
            if hmac.compare_digest(digest, c.get("token_sha256", "")) and c.get("status") == "active":
                tools = c.get("tools")
                match = (client_id, None if tools is None else frozenset(tools))
        return match

    def authenticate(self, token: str | None) -> str | None:
        """Return the agent id for a valid, active token, else None."""
        return self.identify(token)[0]

    def tools_of(self, token: str | None) -> frozenset[str] | None:
        """The tools a scoped token was minted for; None for an agent's ordinary token (or no valid token)."""
        return self.identify(token)[1]

    def list(self) -> dict:
        return {cid: {k: v for k, v in c.items() if k != "token_sha256"} for cid, c in self._load()["clients"].items()}
