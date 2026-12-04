"""The owner's conversations with the assistant: one JSON file per conversation under <home>/assistant/chats/.

A conversation is a list of turns; a turn is one question and its answer, and everything memoryd knows about where the
answer came from:
  - `where`: the page the owner had open, as identifiers only (screen, workflow id, moment ref, day, agent, receipt);
  - `refs`: every moment the turn's text derives from, with its time: the moments the page context and the tool calls
    released, and the `refs` of every earlier turn whose words went into this turn's kickoff (the model may repeat
    them). That union is what Forget, a new exclusion and retention check.
  - `receipts`: the receipt of what was sent to the model, then the receipt of every read the model made.

The store holds memory-derived content (the answers, the proposals, and questions that may quote what the owner saw),
so it is registered in memoryd/stores.py. When a moment a turn derives from is gone, the turn keeps only its shape and
says why (`remove`): the question, the answer, the page identity, the references and the proposal all go. Files are
written whole with files.write_json (private, crash-safe); deleting a conversation removes its file.
"""

from __future__ import annotations

import re
import secrets
import threading
from pathlib import Path

from ..files import read_json, secure_dir, write_json

SCHEMA = 1
_ID = re.compile(r"^[cpt]_[0-9a-f]{12}$")
REMOVED = "removed"
REASONS = {
    "forgotten": "Forget deleted memory this answer used",
    "excluded": "a new exclusion removed memory this answer used",
    "expired": "memory this answer used expired under your retention setting",
    "gone": "memory this answer used left your memory while it was being written",
}


def new_id(prefix: str) -> str:
    return f"{prefix}_{secrets.token_hex(6)}"


def valid_id(value, prefix: str) -> bool:
    return isinstance(value, str) and bool(_ID.match(value)) and value.startswith(prefix + "_")


def remove(turn: dict, reason: str, at: str) -> None:
    """Keep the turn's place and shape, drop everything it said or pointed at, and say why."""
    keep = {k: turn.get(k) for k in ("id", "asked_at", "finished_at", "model", "cost", "receipts") if turn.get(k) is not None}
    turn.clear()
    turn.update(keep, state=REMOVED, removed={"reason": reason, "why": REASONS.get(reason, reason), "at": at})


class Conversations:
    def __init__(self, home: Path):
        self.root = secure_dir(Path(home) / "assistant")
        self.dir = secure_dir(self.root / "chats")
        self.lock = threading.RLock()

    def path(self, chat_id: str) -> Path:
        if not valid_id(chat_id, "c"):
            raise KeyError(chat_id)
        return self.dir / f"{chat_id}.json"

    def load(self, chat_id: str) -> dict | None:
        try:
            p = self.path(chat_id)
        except KeyError:
            return None
        data = read_json(p, None)
        return data if isinstance(data, dict) and data.get("schemaVersion") == SCHEMA else None

    def save(self, chat: dict) -> None:
        with self.lock:
            write_json(self.path(chat["id"]), chat)

    @staticmethod
    def new(now: str, mode: str = "chat", workflow_id: str | None = None) -> dict:
        """A conversation not yet saved: it is written with its first turn."""
        chat = {"schemaVersion": SCHEMA, "id": new_id("c"), "created_at": now, "updated_at": now, "mode": mode, "turns": []}
        if workflow_id:
            chat["workflow_id"] = workflow_id
        return chat

    def delete(self, chat_id: str) -> bool:
        with self.lock:
            try:
                p = self.path(chat_id)
            except KeyError:
                return False
            existed = p.exists()
            p.unlink(missing_ok=True)
            for tmp in self.dir.glob(f".{p.name}.*.tmp"):  # a write a crash cut short
                tmp.unlink(missing_ok=True)
            return existed

    def ids(self) -> list[str]:
        return sorted(p.stem for p in self.dir.glob("c_*.json") if valid_id(p.stem, "c"))

    def all(self) -> list[dict]:
        return [c for c in (self.load(i) for i in self.ids()) if c is not None]

    def files(self) -> list[Path]:
        return sorted(p for p in self.root.rglob("*") if p.is_file())
