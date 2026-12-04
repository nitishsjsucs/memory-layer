"""The ingestor: pulls new moments from the capture service's search API into memory.sqlite.

- One time cursor per content type (ocr, accessibility, audio, input). Each pass asks for moments from
  `cursor - OVERLAP` to now in ascending order, page by page; refs are unique, so the overlap only
  re-reads, never duplicates. The overlap catches moments the capture service writes late (audio
  transcription finishes after the fact).
- Exclusion re-check: moments matching the policy's `ingest.exclude` rules are dropped here even if the
  capture service's own ignore lists missed them. When the rules change, already stored matches are purged.
- Ingest-time redaction: the policy's `ingest.redact` types (keys and card numbers by default) are masked
  before anything is stored, in every stored string: text, window title, URL and speaker. URLs also lose their
  credentials, query values and fragment (see `clean_url`). Release-time redaction per grant still runs on the way out.
- Forget: a moment inside a forgotten range is never stored again; `MemoryIndex.add` re-checks the ranges inside its
  own write transaction, so a page fetched before a Forget cannot land after it.
- Embedding is not part of a pass: `Runtime.ingest_now` runs it after the ingest lock is released, in small batches.
"""

from __future__ import annotations

import re
import time
from collections import Counter
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from typing import Callable

from .capture import CaptureClient, CaptureError, Moment
from .index import MemoryIndex
from .policy import Policy
from .redact import redact

CONTENT_TYPES = ("ocr", "accessibility", "audio", "input")
OVERLAP = timedelta(minutes=5)

_USERINFO = re.compile(r"^([A-Za-z][A-Za-z0-9+.-]*://)[^/?#@]*@")
_PARAM_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_.\-\[\]]{0,31}")


def clean_url(url: str | None, types, counts: Counter | None = None) -> str | None:
    """The URL as it is stored: scheme, host, port and the masked path, plus the names of its query parameters.

    Query values, the fragment and any user:password@ are dropped, because that is where tokens, session ids and
    one-time links live. Scope and exclusions match on the host only. The parameter names stay because workflow
    discovery tells pages apart by them (`?order` and `?order&refund` are different steps). A part without `=` (which
    may be a token on its own) and a name that does not look like an identifier are dropped too.
    """
    if not url:
        return url
    base = url.split("#", 1)[0]
    base, _, query = base.partition("?")
    base = _USERINFO.sub(r"\1", base)
    r = redact(base, types)
    if counts is not None:
        counts.update(r.counts)
    pairs = (part.split("=", 1)[0] for part in query.split("&") if "=" in part)  # a bare part may be a token itself
    names = list(dict.fromkeys(k for k in pairs if _PARAM_NAME.fullmatch(k)))
    return r.text + ("?" + "&".join(names) if names else "")


def mask_fields(window: str | None, url: str | None, speaker: str | None, types,
                counts: Counter | None = None) -> tuple[str | None, str | None, str | None]:
    """Window title, URL and speaker as ingest stores them (the same masking as the text)."""
    def mask(v: str | None) -> str | None:
        if not v:
            return v
        r = redact(v, types)
        if counts is not None:
            counts.update(r.counts)
        return r.text

    return mask(window), clean_url(url, types, counts), mask(speaker)


def mask_moment(m: Moment, types) -> tuple[Moment, Counter]:
    """The moment as it is stored: every string masked with the ingest redaction types. Returns it and the counts."""
    counts: Counter = Counter()
    r = redact(m.text, types)
    counts.update(r.counts)
    window, url, speaker = mask_fields(m.window, m.url, m.speaker, types, counts)
    if (r.text, window, url, speaker) == (m.text, m.window, m.url, m.speaker):
        return m, counts
    return replace(m, text=r.text, window=window, url=url, speaker=speaker), counts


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

    def upgrade(self, policy: Policy | None = None) -> dict | None:
        """Once per start: bring an index written by an older memoryd up to date (mask its window titles, URLs and
        speakers as ingest now does, rebuild every chunk's label, and scrub the file). None when there was nothing to do.
        `policy`: the one to mask with (a locked start passes the first valid one, from inside the policy's lock)."""
        types = (policy or self.policy()).ingest.redact
        return self.index.upgrade(lambda w, u, sp: mask_fields(w, u, sp, types))

    def run_once(self, embed: bool = True) -> IngestReport:
        """One ingest pass. `embed=False` leaves embedding to the caller (the runtime runs it outside its ingest lock)."""
        t0 = time.perf_counter()
        rep = IngestReport()
        if self.index.scrub_pending:  # an earlier scrub found a reader holding the WAL
            self.index.scrub()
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
                    masked, counts = mask_moment(m, rules.redact)
                    if fresh:
                        rep.masked.update(counts)
                    keep.append(masked)
                late: dict = {}
                a, d, mg = self.index.add(keep, now, merge_similarity=rules.merge_similarity, counts=late)
                rep.forgotten_skipped += late.get("forgotten", 0)  # forgotten after this pass read the ranges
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
        if embed and self.embedder is not None:
            try:
                rep.embedded = self.index.embed_pending(self.embedder)
            except Exception as e:  # keyword search keeps working without vectors
                rep.errors.append(f"embeddings: {e}")
        rep.seconds = time.perf_counter() - t0
        return rep
