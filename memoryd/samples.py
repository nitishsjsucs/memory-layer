"""How each of the sandbox's replayed runs was made, read from its fixture.

The sandbox (`memoryd dev`) replays runs so the guided demo needs no model. One was recorded from a real model run (the
workflow agents' week, fixtures/workflow_run/sample_week.json); the others were written by hand in the shape a run
takes. The console labels each from this ("recorded run" or "sample run"), so it stays right when a hand-written
fixture is replaced by a real recording: the fixture's own `made` field says which it is, and nothing else does.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

MADE = ("by_hand", "recorded")


@lru_cache(maxsize=16)
def _read(path: str, stamp: tuple[int, int]) -> dict:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    made = data.get("made") if isinstance(data, dict) else None
    model = data.get("model") if isinstance(data, dict) else None
    # Only a fixture that says it was recorded is called recorded: the safe label is "sample".
    return {"made": made if made in MADE else "by_hand", "model": model if isinstance(model, str) and made == "recorded" else None}


def sample(path: Path) -> dict | None:
    """`{"made": "by_hand" | "recorded", "model": str | None}` for one fixture, or None when it cannot be read. Cached
    per file version: the larger fixtures are read once, not on every status poll."""
    try:
        st = path.stat()
        return dict(_read(str(path), (st.st_mtime_ns, st.st_size)))
    except (OSError, ValueError):
        return None


def for_settings(settings, path: Path) -> dict | None:
    """`sample(path)` in the sandbox only; None for a real memoryd, which replays nothing."""
    return sample(path) if getattr(settings, "demo", False) else None
