"""The ingestor: pulls new moments from the capture service's search API into memory.sqlite.

- One time cursor per content type (ocr, accessibility, audio, input). Each pass asks for moments from
  `cursor - OVERLAP` to now in ascending order, page by page; refs are unique, so the overlap only
  re-reads, never duplicates. The overlap catches moments the capture service writes late (audio
  transcription finishes after the fact).
- Exclusion re-check: moments matching the policy's `ingest.exclude` rules are dropped here even if the
  capture service's own ignore lists missed them. When the rules change, already stored matches are purged.
- Ingest-time redaction: the policy's `ingest.redact` types (keys and card numbers by default) are masked
  before anything is stored. Release-time redaction per grant still runs on the way out.
"""

from __future__ import annotations

import time
from collections import Counter
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from typing import Callable

from .capture import CaptureClient, CaptureError
from .index import MemoryIndex
from .policy import Policy
from .redact import redact

CONTENT_TYPES = ("ocr", "accessibility", "audio", "input")
OVERLAP = timedelta(minutes=5)


@dataclass
class IngestReport:
    fetched: int = 0
    added: int = 0
    duplicates: int = 0
    excluded: int = 0
    purged: int = 0
    expired: int = 0
    merged: int = 0
    forgotten_skipped: int = 0
    embedded: int = 0
    masked: Counter = field(default_factory=Counter)
    per_type: dict = field(default_factory=dict)
    errors: list = field(default_factory=list)
    seconds: float = 0.0

    def to_dict(self) -> dict:
        return {
            "fetched": self.fetched, "added": self.added, "duplicates": self.duplicates, "excluded": self.excluded,
            "purged": self.purged, "expired": self.expired, "merged": self.merged, "forgotten_skipped": self.forgotten_skipped, "embedded": self.embedded, "masked": dict(self.masked), "per_type": self.per_type, "errors": self.errors,
            "seconds": round(self.seconds, 3),
        }


class Ingestor:
    def __init__(self, capture: CaptureClient, index: MemoryIndex, policy: Callable[[], Policy],
                 clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
                 backfill_hours: int = 168, page_size: int = 200, max_pages: int = 50, embedder=None):
        self.capture, self.index, self.policy, self.clock = capture, index, policy, clock
        self.embedder = embedder
        self.backfill = timedelta(hours=backfill_hours)
        self.page_size, self.max_pages = page_size, max_pages

    def run_once(self) -> IngestReport:
        t0 = time.perf_counter()
        rep = IngestReport()
        rules = self.policy().ingest
        rep.purged = self.index.sync_exclusions(rules.exclude)
        now = self.clock()
        rep.expired = self.index.apply_retention(rules.retention_days, now)
        cutoff = now - timedelta(days=rules.retention_days) if rules.retention_days else None
        forgotten = self.index.forgotten()
        counted: set[str] = set()  # one moment can come back under two content types; count it once
        for ct in CONTENT_TYPES:
            cursor = self.index.cursor(ct)
            start = (cursor - OVERLAP) if cursor else now - self.backfill
            newest = cursor or start
            got = added = 0
            failed = False
            for page in range(self.max_pages):
                try:
                    batch = self.capture.search(None, content_type=ct, start=start, end=now,
                                                limit=self.page_size, offset=page * self.page_size, order="ascending")
                except CaptureError as e:
                    rep.errors.append(f"{ct}: {e}")
                    failed = True
                    break
                got += len(batch)
                keep = []
                for m in batch:
                    newest = max(newest, m.ts)
                    fresh = (cursor is None or m.ts > cursor) and m.ref not in counted  # overlap re-reads are not counted twice
                    counted.add(m.ref)
                    if rules.exclude.matches(m.app, m.window, m.url):
                        rep.excluded += fresh
                        continue
                    if cutoff is not None and m.ts < cutoff:
                        continue  # past the index's retention: never re-added from the capture service
                    if forgotten and self.index.is_forgotten(m.ts, forgotten):
                        rep.forgotten_skipped += fresh
                        continue
                    r = redact(m.text, rules.redact)
                    if fresh:
                        rep.masked.update(r.counts)
                    keep.append(replace(m, text=r.text) if r.counts else m)
                a, d, mg = self.index.add(keep, now, merge_similarity=rules.merge_similarity)
                added += a
                rep.duplicates += d
                rep.merged += mg
                if len(batch) < self.page_size:
                    break
            rep.fetched += got
            rep.added += added
            rep.per_type[ct] = {"fetched": got, "added": added}
            if not failed:
                self.index.set_cursor(ct, min(newest, now), now, added)
        self.index.add_excluded(rep.excluded)
        if self.embedder is not None:
            try:
                rep.embedded = self.index.embed_pending(self.embedder)
            except Exception as e:  # keyword search keeps working without vectors
                rep.errors.append(f"embeddings: {e}")
        rep.seconds = time.perf_counter() - t0
        return rep
