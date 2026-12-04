"""The store registry: every place memoryd keeps something derived from memory, and how to remove it again.

Forget is a promise about every store, so it is not left to each feature to remember. A store that holds anything
derived from memory registers here with two callbacks:

  forget(start, end)  remove everything that came from moments in [start, end] (the owner's Forget, and retention)
  reconcile(reason)   the index just lost moments for another reason: "excluded" (a new exclusion purged them) or
                      "expired" (retention). Drop or flag whatever cites references that no longer resolve. The two
                      reasons may be treated differently: an exclusion is the owner saying "this should never have
                      been stored", while expiry only ends how long verbatim memory is kept.

`Runtime.forget` runs every store's `forget` in registration order, each one isolated: a failing store is reported on
the receipt and the others still run. That isolation is what lets a store that must read the range first (workflows)
be registered before the index: the index still always runs and records the range as forgotten. `tests/test_stores.py` plants a marker in memory, lets every feature copy it, forgets it, and then
reads every file under the data folder byte by byte. A new store that is not registered here fails that test.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable

HOLDS = ("memory", "owner", "none")  # masked text from memory / the owner's own words / no content


@dataclass
class Store:
    name: str
    holds: str
    paths: Callable[[], list[Path]]
    forget: Callable[[datetime, datetime], dict | int | None] | None = None
    reconcile: Callable[[str], dict | int | None] | None = None


class StoreRegistry:
    def __init__(self):
        self._stores: list[Store] = []

    def register(self, name: str, *, holds: str, paths: Callable[[], list[Path]],
                 forget: Callable[[datetime, datetime], dict | int | None] | None = None,
                 reconcile: Callable[[str], dict | int | None] | None = None) -> Store:
        if holds not in HOLDS:
            raise ValueError(f"holds must be one of {HOLDS}")
        if holds == "memory" and forget is None:
            raise ValueError(f"store {name!r} holds memory content, so it must say how to forget a range")
        if any(s.name == name for s in self._stores):
            raise ValueError(f"store {name!r} is already registered")
        store = Store(name, holds, paths, forget, reconcile)
        self._stores.append(store)
        return store

    def all(self) -> list[Store]:
        return list(self._stores)

    def _each(self, attr: str, *args) -> tuple[dict, dict]:
        """Run one callback on every store, in registration order. One store failing never stops the others."""
        counts, errors = {}, {}
        for s in self._stores:
            fn = getattr(s, attr)
            if fn is None:
                continue
            try:
                out = fn(*args)
            except Exception as e:  # noqa: BLE001 - reported on the receipt; the remaining stores must still run
                errors[s.name] = f"{type(e).__name__}: {e}"[:300]
                continue
            if out:
                counts[s.name] = out
        return counts, errors

    def forget_all(self, start: datetime, end: datetime) -> tuple[dict, dict]:
        return self._each("forget", start, end)

    def reconcile_all(self, reason: str) -> tuple[dict, dict]:
        if reason not in ("excluded", "expired"):
            raise ValueError("reason must be 'excluded' or 'expired'")
        return self._each("reconcile", reason)

    def describe(self) -> list[dict]:
        return [{"name": s.name, "holds": s.holds, "paths": [str(p) for p in s.paths()],
                 "forget": s.forget is not None, "reconcile": s.reconcile is not None} for s in self._stores]
