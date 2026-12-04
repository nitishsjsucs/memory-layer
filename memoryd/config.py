"""Settings, from environment variables with local-only defaults."""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class Settings:
    home: Path
    host: str
    port: int
    capture_url: str
    capture_key: str | None
    retrieval: str = "index"  # index (Phase 1) | capture (Phase 0 post-filter baseline)
    search: str = "keyword"  # hybrid (keyword + local embeddings, the default via env) | keyword
    ingest_interval: float = 10.0  # seconds between ingest passes while serving; 0 turns the loop off
    backfill_hours: int = 168  # how far back the first ingest pass reaches
    notify: bool = True  # macOS notification when an agent asks for consent
    demo: bool = False  # sandbox only (memoryd dev): enables /v1/demo/* for the console's guided demo

    @property
    def policy_path(self) -> Path:
        override = os.environ.get("MEMORYLAYER_POLICY")
        if override:
            return Path(override).expanduser()
        local = self.home / "policy.yaml"
        return local if local.exists() else REPO_ROOT / "policy" / "policy.yaml"

    @property
    def clients_path(self) -> Path:
        return self.home / "clients.json"

    @property
    def index_path(self) -> Path:
        return self.home / "memory.sqlite"

    @property
    def ledger_path(self) -> Path:
        return self.home / "ledger.sqlite"

    @property
    def console_token_path(self) -> Path:
        return self.home / "run" / "console.token"


def _key_file(path: Path) -> str | None:
    """The capture API key that capture/run.sh keeps next to memoryd's data (mode 0600)."""
    try:
        return path.read_text(encoding="utf-8").strip() or None
    except OSError:
        return None


def load_settings() -> Settings:
    host = os.environ.get("MEMORYLAYER_HOST", "127.0.0.1")
    if host not in ("127.0.0.1", "localhost", "::1"):
        raise SystemExit("memoryd only binds to loopback (127.0.0.1); refusing MEMORYLAYER_HOST=" + host)
    retrieval = os.environ.get("MEMORYLAYER_RETRIEVAL", "index")
    if retrieval not in ("index", "capture"):
        raise SystemExit("MEMORYLAYER_RETRIEVAL must be index or capture")
    home = Path(os.environ.get("MEMORYLAYER_HOME", "~/.memorylayer")).expanduser()
    return Settings(
        home=home,
        host=host,
        port=int(os.environ.get("MEMORYLAYER_PORT", "7341")),
        capture_url=os.environ.get("MEMORYLAYER_CAPTURE_URL", "http://127.0.0.1:3030").rstrip("/"),
        capture_key=os.environ.get("MEMORYLAYER_CAPTURE_KEY") or _key_file(home / "capture.key"),
        retrieval=retrieval,
        search=os.environ.get("MEMORYLAYER_SEARCH", "hybrid"),
        ingest_interval=float(os.environ.get("MEMORYLAYER_INGEST_INTERVAL", "10")),
        backfill_hours=int(os.environ.get("MEMORYLAYER_BACKFILL_HOURS", "168")),
        notify=os.environ.get("MEMORYLAYER_NOTIFY", "1") == "1" and sys.platform == "darwin",
        demo=os.environ.get("MEMORYLAYER_DEMO") == "1",
    )
