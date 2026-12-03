"""Client for the capture service's local search API, normalising hits into Moments.

Contract (pinned 2 Dec 2026): GET /search with q, content_type (all|ocr|audio|input|accessibility),
start_time, end_time (ISO 8601), app_name, window_name, browser_url, limit, offset, order; header
`Authorization: Bearer <key>`. Response: {"data": [{"type": "OCR"|"Audio"|"Input", "content": {...}}],
"pagination": {"limit", "offset", "total"}}. Accessibility text arrives as type "OCR" with
content.text_source == "accessibility". Never send filter_pii=true: some of its modes call a cloud service.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timezone

import httpx


@dataclass(frozen=True)
class Moment:
    ref: str  # "frame:123" (OCR) | "ax:123" (accessibility text of frame 123) | "audio:45" | "input:9"
    ts: datetime  # timezone-aware, UTC
    source: str  # screen | audio | input
    text: str
    app: str | None = None
    window: str | None = None
    url: str | None = None
    speaker: str | None = None
    text_source: str | None = None  # accessibility | ocr | transcript | input


_FRACTION = re.compile(r"(\.\d{6})\d+")
_INVISIBLE = re.compile("[\u200b-\u200f\u202a-\u202e\u2066-\u2069\ufeff]")


def clean_name(value: str | None) -> str | None:
    """App and window names sometimes carry invisible direction marks (e.g. U+200E before "WhatsApp")."""
    if not value:
        return None
    v = _INVISIBLE.sub("", value).strip()
    return v or None


def parse_ts(value: str) -> datetime:
    v = _FRACTION.sub(r"\1", value.strip()).replace("Z", "+00:00")
    dt = datetime.fromisoformat(v)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def parse_hit(hit: dict) -> Moment | None:
    kind, c = hit.get("type"), hit.get("content") or {}
    try:
        if kind == "OCR":
            text_source = c.get("text_source") or "ocr"
            return Moment(
                # OCR and accessibility text can both exist for one frame; keep them as separate moments.
                ref=f"{'ax' if text_source == 'accessibility' else 'frame'}:{c['frame_id']}",
                ts=parse_ts(c["timestamp"]),
                source="screen",
                text=c.get("text") or "",
                app=clean_name(c.get("app_name")),
                window=clean_name(c.get("window_name")),
                url=c.get("browser_url") or None,
                text_source=text_source,
            )
        if kind == "Audio":
            speaker = (c.get("speaker") or {}).get("name") or c.get("speaker_label")
            return Moment(
                ref=f"audio:{c['chunk_id']}",
                ts=parse_ts(c["timestamp"]),
                source="audio",
                text=c.get("transcription") or c.get("text") or "",
                speaker=speaker,
                text_source="transcript",
            )
        if kind == "Input":
            # Clicks, scrolls and app switches carry no content (their text is empty, the event type or the app name).
            # Only events with real text (clipboard, typed text when enabled) become moments.
            text = (c.get("text_content") or "").strip()
            if not text or text in (c.get("event_type"), c.get("app_name"), c.get("window_title")):
                return None
            return Moment(
                ref=f"input:{c['id']}",
                ts=parse_ts(c["timestamp"]),
                source="input",
                text=text,
                app=clean_name(c.get("app_name")),
                window=clean_name(c.get("window_title")),
                url=c.get("browser_url") or None,
                text_source="input",
            )
    except (KeyError, ValueError):
        return None
    return None  # Memory, Parsed and legacy UI rows are not ingested or released


class CaptureError(RuntimeError):
    pass


class CaptureClient:
    def __init__(self, base_url: str, api_key: str | None, timeout: float = 5.0, http: httpx.Client | None = None):
        headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        self._external_http = http is not None
        if http is not None:  # tests pass a starlette TestClient (an httpx.Client) bound to the fixture app
            http.headers.update(headers)
        self._http = http or httpx.Client(base_url=base_url, headers=headers, timeout=timeout)

    def health(self) -> dict:
        r = self._http.get("/health")
        r.raise_for_status()
        return r.json()

    def search(
        self,
        q: str | None,
        *,
        content_type: str = "all",
        start: datetime | None = None,
        end: datetime | None = None,
        app_name: str | None = None,
        limit: int = 20,
        offset: int = 0,
        order: str | None = None,
    ) -> list[Moment]:
        params: dict[str, str | int] = {"content_type": content_type, "limit": limit, "offset": offset}
        if order:
            params["order"] = order
        if q:
            params["q"] = q
        if start:
            params["start_time"] = start.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
        if end:
            params["end_time"] = end.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
        if app_name:
            params["app_name"] = app_name
        try:
            r = self._http.get("/search", params=params)
        except httpx.HTTPError as e:
            raise CaptureError(f"capture service unreachable: {e}") from e
        if r.status_code in (401, 403):
            raise CaptureError("capture service rejected the API key (set MEMORYLAYER_CAPTURE_KEY)")
        if r.status_code >= 400:
            raise CaptureError(f"capture service error {r.status_code}")
        moments = (parse_hit(h) for h in r.json().get("data", []))
        return [m for m in moments if m is not None]


def capture_args(ex) -> list[str]:
    """The capture service's own ignore flags for the policy's exclusions, so excluded apps, windows and sites are
    never recorded in the first place (memoryd still re-checks every moment at ingest).

    apps -> `--ignored-windows "<app>::"` (the whole app); window globs `*x*`, `x*`, `*x` -> `--ignored-windows "::x"`
    (any window whose title contains x; for `x*` and `*x` slightly broader than the glob); globs with other wildcards
    are left to the ingest re-check; domains -> `--url-block d` and `--url-block d:subdomains`.
    """
    out: list[str] = []
    for app in sorted(ex.apps):
        out += ["--ignored-windows", f"{app}::"]
    for g in ex.window_globs:
        core = g.strip("*")
        if core and not any(ch in core for ch in "*?"):
            out += ["--ignored-windows", f"::{core}"]
    for d in sorted(ex.url_domains):
        out += ["--url-block", d, "--url-block", f"{d}:subdomains"]
    return out


class CaptureControl:
    """Pause and resume the capture service's recording (screen monitors and audio) through its local API."""

    def __init__(self, client: CaptureClient):
        self._http = client._http
        self._slow = {} if getattr(client, "_external_http", False) else {"timeout": 60}  # deletes can take a while

    def _post(self, path: str, body: dict | None = None) -> None:
        try:
            r = self._http.post(path, json=body) if body is not None else self._http.post(path)
        except httpx.HTTPError as e:
            raise CaptureError(f"capture service unreachable: {e}") from e
        if r.status_code >= 400 and r.status_code != 409:  # 409: audio is disabled in this capture set-up
            raise CaptureError(f"capture service refused {path} ({r.status_code})")

    def monitors(self) -> list[dict]:
        try:
            r = self._http.get("/vision/device/status")
            r.raise_for_status()
            return r.json()
        except (httpx.HTTPError, ValueError) as e:
            raise CaptureError(f"capture service unreachable: {e}") from e

    def recording(self) -> dict:
        """{"screen": bool, "audio": bool}: whether anything is being recorded right now."""
        mons = self.monitors()
        try:
            r = self._http.get("/audio/device/status")
            devices = r.json() if r.status_code == 200 else []
        except (httpx.HTTPError, ValueError):
            devices = []
        return {
            "screen": any(m.get("active") and not m.get("user_disabled") for m in mons),
            "audio": any(d.get("is_running") for d in devices),
        }

    def delete_range(self, start: datetime, end: datetime) -> dict:
        """Delete everything the capture service holds in [start, end]: screenshots, audio files and their rows."""
        body = {"start": start.astimezone(timezone.utc).isoformat().replace("+00:00", "Z"),
                "end": end.astimezone(timezone.utc).isoformat().replace("+00:00", "Z"), "local_only": True}
        try:
            r = self._http.post("/data/delete-range", json=body, **self._slow)
        except httpx.HTTPError as e:
            raise CaptureError(f"capture service unreachable: {e}") from e
        if r.status_code >= 400:
            raise CaptureError(f"capture service refused the delete ({r.status_code})")
        return r.json()

    def pause(self) -> None:
        for m in self.monitors():
            self._post("/vision/device/stop", {"monitor_id": m["id"]})
        self._post("/audio/stop")

    def resume(self) -> None:
        for m in self.monitors():
            self._post("/vision/device/start", {"monitor_id": m["id"]})
        self._post("/audio/start")

