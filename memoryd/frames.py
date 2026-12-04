"""Frames (the screenshots behind screen moments), for the owner only.

Promise 5: pixels are shown to the owner only. A screenshot cannot be masked the way text can, so a frame never goes
to an agent over MCP, never to a model (the workflow agents, skill drafting) and never into a team share. The only way
to a frame is the Control API (memoryd/control.py, console token), which calls `Frames.get`. Nothing here is
reachable from the gate, the MCP tools, the drafting prompt or a projection, and tests/test_frames.py checks their
outputs.

The console never talks to the capture service: memoryd fetches a frame on the owner's behalf, and only when
- the reference resolves to a moment the index still holds, so a forgotten, excluded or expired moment's frame
  cannot be fetched even while the capture service still has it (and it is re-checked after the fetch, in case a
  Forget ran meanwhile);
- the moment is not excluded by the current rules and not past the retention cutoff (the next ingest pass purges such
  moments; this closes the gap until then);
- the capture service's own metadata for the frame names exactly the moment's time (ids can be reused after the
  capture service switches databases, and a wrong picture is worse than none);
- the capture service answers with the frame's own pixels (fallback=false), of an accepted type and size.

memoryd keeps no copy: no disk cache and no memory cache, so there is nothing for Forget to reach here. The pixels
pass through one request and the response tells the browser not to store them.
"""

from __future__ import annotations

import re
import threading
from dataclasses import dataclass
from datetime import timedelta

from .capture import CaptureError, FrameGone, FramePending, Moment, frame_id_of

IMAGE_TYPES = ("image/jpeg", "image/png", "image/webp")
SVG = "image/svg+xml"  # the sandbox's sample frames only (fixture_capture.py), never from the real capture service
MAX_IMAGE_BYTES = 16 * 1024 * 1024
MAX_THUMBNAIL_BYTES = 4 * 1024 * 1024
THUMBNAIL_WIDTH = 384  # the capture service's default; 64 to 1920
REF = re.compile(r"^(frame|ax|audio|input):\d{1,18}$")

# What a sample SVG may contain: plain shapes and text. No scripts, links, styles, external references or entities, so
# even a sample frame opened on its own can do nothing but draw. Anything else is refused.
_SVG_ELEMENTS = {"svg", "g", "rect", "line", "circle", "text", "tspan", "title", "desc"}
_SVG_FORBIDDEN = re.compile(rb"<!|<\?|href|url\s*\(|javascript:|\bon[a-z]+\s*=|@import|<style|<script|foreignobject", re.I)

# Headers on every frame response: the browser keeps no copy (no-store), never guesses another type (nosniff), never
# lets another site embed the image (CORP), and a frame opened on its own runs nothing (sandbox CSP).
NO_STORE = {"Cache-Control": "no-store, private, max-age=0", "Pragma": "no-cache", "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "no-referrer"}
FRAME_HEADERS = {**NO_STORE, "Cross-Origin-Resource-Policy": "same-origin",
                 "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; sandbox"}


class FrameError(Exception):
    """Why a frame is not shown. `code` is what the console turns into a state; `status` the HTTP status."""

    def __init__(self, code: str, status: int, message: str):
        super().__init__(message)
        self.code, self.status, self.message = code, status, message

    def body(self) -> dict:
        return {"error": self.message, "code": self.code}


@dataclass(frozen=True)
class Frame:
    data: bytes
    content_type: str
    moment: Moment


def safe_svg(data: bytes) -> bool:
    """A sample frame: an SVG of plain shapes and text only (see _SVG_ELEMENTS)."""
    head = data.lstrip()[:5].lower()
    if head != b"<svg " or _SVG_FORBIDDEN.search(data):
        return False
    names = {m.lower() for m in re.findall(rb"<\s*([A-Za-z][A-Za-z0-9:_-]*)", data)}
    return names <= {n.encode() for n in _SVG_ELEMENTS}


class Frames:
    """Fetches one frame for the owner. Holds no pixels between calls."""

    def __init__(self, index, capture, policy, clock, *, sample_frames: bool = False, parallel: int = 4):
        self.index, self.capture, self.policy, self.clock = index, capture, policy, clock
        self.sample_frames = sample_frames  # the sandbox: the stand-in capture service draws SVG sample frames
        self._slots = threading.BoundedSemaphore(parallel)  # the console asks for at most 3 at once; this bounds memoryd

    def _held(self, ref: str) -> Moment:
        """The moment behind `ref`, if the owner's memory still holds it and nothing now excludes it."""
        m = self.index.moments_by_refs([ref]).get(ref)
        if m is None:
            raise FrameError("no_moment", 404, "Memory no longer holds this moment (or never did).")
        rules = self.policy().ingest
        if rules.exclude.matches(m.app, m.window, m.url):
            raise FrameError("no_moment", 404, "This moment is excluded by your rules.")
        if rules.retention_days and m.ts < self.clock() - timedelta(days=rules.retention_days):
            raise FrameError("no_moment", 404, "This moment has expired under your retention setting.")
        return m

    def get(self, ref: str, *, width: int | None = None) -> Frame:
        """The frame behind a moment reference: its thumbnail at `width` px, or the full image when width is None."""
        if not REF.match(ref or ""):
            raise FrameError("bad_ref", 400, "Not a moment reference.")
        if width is not None and not 64 <= width <= 1920:
            raise FrameError("bad_width", 400, "width must be from 64 to 1920")
        m = self._held(ref)
        fid = frame_id_of(m.ref) if m.source == "screen" else None
        if fid is None:
            raise FrameError("no_frame", 404, "This moment has no frame: it was heard or typed, not seen.")
        types = IMAGE_TYPES + ((SVG,) if self.sample_frames else ())
        limit = MAX_IMAGE_BYTES if width is None else MAX_THUMBNAIL_BYTES
        with self._slots:
            try:
                seen_at = self.capture.frame_time(fid)
                if seen_at != m.ts:
                    raise FrameError("frame_mismatch", 404, "The capture service's frame with this id is from another time.")
                data, ctype = self.capture.frame_image(fid, width=width, types=types, limit=limit)
            except FramePending as e:
                raise FrameError("privacy_pending", 503, "Still being checked for private content.") from e
            except FrameGone as e:
                raise FrameError("frame_unavailable", 404, "The capture service no longer has this frame.") from e
            except CaptureError as e:
                raise FrameError("capture_error", 502, str(e)) from e
        if ctype == SVG and not safe_svg(data):
            raise FrameError("capture_error", 502, "The sample frame is not a plain drawing.")
        self._held(ref)  # a Forget or a new exclusion may have run while the pixels were on their way
        return Frame(data, ctype, m)
