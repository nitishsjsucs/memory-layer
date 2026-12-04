"""A stand-in for the capture service's /search API, serving fixtures/capture_day.json (and, with --week, fixtures/work_week.json).

Use it to develop and demo the gate without capture running, and as the contract-test fixture:
it speaks the same request parameters, bearer-key auth and response shape as the real API.
It also answers the frame routes (/frames/{id}, /frames/{id}/thumbnail, /frames/{id}/metadata) with a drawn sample
frame for each sample screen moment, and its delete-range takes those frames with the moments.
"""

from __future__ import annotations

import hmac
import json
import re
import textwrap
from datetime import datetime, timedelta, timezone
from pathlib import Path

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from .capture import parse_ts
from .config import REPO_ROOT
from .voice_sample import sample_transcription_route

DEFAULT_FIXTURE = REPO_ROOT / "fixtures" / "capture_day.json"
WEEK_FIXTURE = REPO_ROOT / "fixtures" / "work_week.json"


def _place(moments: list[dict], now: datetime) -> list[dict]:
    """Put the HH:MM:SS local times on today, or on an earlier day when a moment has "day": -N.

    If today's last moment is still in the future, shift today's moments earlier (keeping the gaps) so they end
    20 minutes ago. The sample day is then always "today" and inside every grant's look-back, whatever time it is
    when you demo. Earlier days stay where they are.
    """
    local_now = now.astimezone()
    placed = []
    for m in moments:
        hh, mm, ss = (int(x) for x in m["time"].split(":"))
        day = local_now + timedelta(days=int(m.get("day", 0)))
        placed.append(day.replace(hour=hh, minute=mm, second=ss, microsecond=0))
    today = [ts for m, ts in zip(moments, placed) if int(m.get("day", 0)) == 0]
    latest = max(today, default=local_now)
    shift = timedelta(0) if latest < local_now else (local_now - timedelta(minutes=20)) - latest
    return [{**m, "id": i, "ts": (ts + (shift if int(m.get("day", 0)) == 0 else timedelta(0))).astimezone(timezone.utc)}
            for i, (m, ts) in enumerate(zip(moments, placed), start=1)]


def _hit(m: dict) -> dict:
    ts = m["ts"].isoformat().replace("+00:00", "Z")
    if m["type"] == "Audio":
        return {"type": "Audio", "content": {
            "chunk_id": m["id"], "transcription": m["text"], "text": m["text"], "timestamp": ts, "file_path": f"audio/{m['id']}.mp4",
            "offset_index": 0, "tags": [], "device_name": "MacBook Pro Microphone", "device_type": "Input",
            "speaker": {"id": sum(map(ord, m.get("speaker", ""))) % 1000, "name": m.get("speaker")}, "speaker_label": m.get("speaker"),
            "speaker_source": "fixture", "speaker_confidence": 0.9, "speaker_provisional": False, "start_time": 0.0, "end_time": 4.0}}
    if m["type"] == "Input":
        return {"type": "Input", "content": {
            "id": m["id"], "timestamp": ts, "event_type": m.get("event_type", "text"), "app_name": m.get("app"),
            "window_title": m.get("window"), "browser_url": m.get("url"), "text_content": m["text"]}}
    return {"type": "OCR", "content": {
        "frame_id": m["id"], "text": m["text"], "timestamp": ts, "file_path": f"frames/{m['id']}.jpg", "offset_index": 0,
        "app_name": m.get("app", ""), "window_name": m.get("window", ""), "tags": [], "frame": None, "frame_name": None,
        "browser_url": m.get("url"), "focused": True, "device_name": "Built-in Retina Display",
        "text_source": m.get("text_source", "ocr"), "event_source": "typing_pause"}}


_TYPES = {"all": {"OCR", "Audio", "Input"}, "ocr": {"OCR"}, "accessibility": {"OCR"}, "audio": {"Audio"}, "input": {"Input"}}

# ---------------------------------------------------------------------------------------------- sample frames
# The sample data has no pixels, so each screen moment gets a drawing of an app window holding its own invented text,
# app and window title, marked "Sample frame". It is an SVG of plain shapes and text (memoryd refuses anything else, see
# frames.safe_svg). Every string is escaped as if it were hostile, including the characters that would let text spell
# an attribute, a link or a stylesheet.
FRAME_W, FRAME_H = 1280, 800
_ESCAPES = {"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;", "=": "&#61;", "(": "&#40;", ":": "&#58;",
            "@": "&#64;"}


def _x(value) -> str:
    text = "".join(_ESCAPES.get(ch, ch) for ch in str(value or "") if ch >= " " or ch == "\t")
    return re.sub(r"(?i)\b(h)(ref)|(f)(oreignobject)", lambda m: f"&#{ord(m.group(1) or m.group(3))};{m.group(2) or m.group(4)}", text)


def _lines(text: str, width: int = 76, most: int = 13) -> list[str]:
    out: list[str] = []
    for para in (text or "").splitlines() or [""]:
        out += textwrap.wrap(para, width) or [""]
    return out[:most - 1] + ["…"] if len(out) > most else out


def sample_frame(m: dict, width: int = FRAME_W) -> bytes:
    """The sample frame for one sample screen moment, `width` px wide (same drawing, scaled)."""
    local = m["ts"].astimezone().strftime("%a %d %b %Y, %H:%M:%S")
    app, window, url = m.get("app") or "App", m.get("window") or "", m.get("url") or ""
    rows = [f'<text x="64" y="{204 + 38 * i}" font-size="26" fill="#1f2937">{_x(line)}</text>' for i, line in enumerate(_lines(m["text"]))]
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{round(width * FRAME_H / FRAME_W)}" '
        f'viewBox="0 0 {FRAME_W} {FRAME_H}" font-family="Helvetica, Arial, sans-serif">',
        f"<title>Sample frame: {_x(app)}, {_x(local)}</title>",
        f'<rect width="{FRAME_W}" height="{FRAME_H}" fill="#e5e7eb"/>',
        f'<rect x="24" y="24" width="{FRAME_W - 48}" height="{FRAME_H - 48}" rx="14" fill="#ffffff" stroke="#9ca3af" stroke-width="2"/>',
        f'<rect x="24" y="24" width="{FRAME_W - 48}" height="56" rx="14" fill="#f3f4f6"/>',
        '<circle cx="56" cy="52" r="8" fill="#ef4444"/><circle cx="82" cy="52" r="8" fill="#f59e0b"/><circle cx="108" cy="52" r="8" fill="#22c55e"/>',
        f'<text x="140" y="59" font-size="20" font-weight="bold" fill="#111827">{_x(app)}</text>',
        f'<text x="{FRAME_W // 2 - 60}" y="59" font-size="18" fill="#374151" text-anchor="middle">{_x(window[:60])}</text>',
        f'<rect x="{FRAME_W - 280}" y="31" width="232" height="42" rx="10" fill="#fde68a" stroke="#b45309" stroke-width="2"/>',
        f'<text x="{FRAME_W - 164}" y="60" font-size="22" font-weight="bold" fill="#78350f" text-anchor="middle">Sample frame</text>',
    ]
    if url:
        parts += [f'<rect x="56" y="100" width="{FRAME_W - 112}" height="40" rx="8" fill="#f3f4f6" stroke="#d1d5db"/>',
                  f'<text x="76" y="127" font-size="17" fill="#4b5563">{_x(url[:110])}</text>']
    parts += rows
    parts += [
        f'<text x="64" y="{FRAME_H - 70}" font-size="16" fill="#6b7280">Invented sample data · {_x(local)}</text>',
        "</svg>",
    ]
    return "".join(parts).encode("utf-8")


def build_fixture_app(api_key: str, fixture: Path = DEFAULT_FIXTURE, now: datetime | None = None, placed: list[dict] | None = None,
                      extra: tuple[Path, ...] = ()) -> Starlette:
    """`placed`: moments that already carry an absolute "ts" (and "id"), e.g. the evaluation corpus; else the sample day,
    plus the moments of any `extra` fixtures (e.g. WEEK_FIXTURE)."""
    if placed is not None:
        moments = list(placed)
    else:
        raw = [m for f in (fixture, *extra) for m in json.loads(f.read_text(encoding="utf-8"))["moments"]]
        moments = _place(raw, now or datetime.now(timezone.utc))

    original = [dict(m) for m in moments]

    def authorized(request: Request) -> bool:
        value = request.headers.get("authorization", "")
        return value.lower().startswith("bearer ") and hmac.compare_digest(value[7:].strip(), api_key)

    async def health(request: Request):
        return JSONResponse({"status": "healthy", "fixture": True, "moments": len(moments)})

    async def search(request: Request):
        if not authorized(request):
            return JSONResponse({"error": "unauthorized: API access requires authentication."}, status_code=403)
        p = request.query_params
        if p.get("filter_pii", "false").lower() == "true":
            return JSONResponse({"error": "filter_pii is not supported by Memory Layer"}, status_code=400)
        types = _TYPES.get(p.get("content_type", "all").lower(), _TYPES["all"])
        q = (p.get("q") or "").lower().split()
        start = parse_ts(p["start_time"]) if p.get("start_time") else None
        end = parse_ts(p["end_time"]) if p.get("end_time") else None
        app = (p.get("app_name") or "").lower()
        rows = []
        for m in moments:
            hay = f"{m['text']} {m.get('window', '')}".lower()
            if m["type"] not in types or (q and not any(t in hay for t in q)):
                continue
            if (start and m["ts"] < start) or (end and m["ts"] > end):
                continue
            if app and app not in (m.get("app") or "").lower():  # fuzzy, like the real API
                continue
            rows.append(m)
        rows.sort(key=lambda m: m["ts"], reverse=p.get("order", "descending") != "ascending")
        limit, offset = int(p.get("limit", 20)), int(p.get("offset", 0))
        page = rows[offset: offset + limit]
        return JSONResponse({"data": [_hit(m) for m in page], "pagination": {"limit": limit, "offset": offset, "total": len(rows)}})

    state = {"screen_paused": False, "audio_running": True}

    async def vision_status(request: Request):
        if not authorized(request):
            return JSONResponse({"error": "unauthorized"}, status_code=403)
        return JSONResponse([{"id": 1, "name": "Fixture display", "active": True, "user_disabled": state["screen_paused"]}])

    async def vision_control(request: Request):
        if not authorized(request):
            return JSONResponse({"error": "unauthorized"}, status_code=403)
        body = await request.json()
        if body.get("monitor_id") != 1:
            return JSONResponse({"error": "unknown monitor"}, status_code=404)
        state["screen_paused"] = request.url.path.endswith("/stop")
        return JSONResponse({"success": True})

    async def audio_status(request: Request):
        return JSONResponse([{"name": "Fixture microphone (input)", "is_running": state["audio_running"], "is_user_disabled": False}])

    async def audio_control(request: Request):
        if not authorized(request):
            return JSONResponse({"error": "unauthorized"}, status_code=403)
        state["audio_running"] = request.url.path.endswith("/start")
        return JSONResponse({"success": True})

    async def delete_range(request: Request):
        if not authorized(request):
            return JSONResponse({"error": "unauthorized"}, status_code=403)
        body = await request.json()
        start, end = parse_ts(body["start"]), parse_ts(body["end"])
        if start >= end:
            return JSONResponse({"error": "start must be before end"}, status_code=400)
        gone = [m for m in moments if start <= m["ts"] <= end]
        moments[:] = [m for m in moments if not (start <= m["ts"] <= end)]
        return JSONResponse({"frames_deleted": sum(m["type"] == "OCR" for m in gone), "audio_transcriptions_deleted": sum(m["type"] == "Audio" for m in gone),
                             "ui_events_deleted": sum(m["type"] == "Input" for m in gone), "audio_chunks_deleted": 0, "video_chunks_deleted": 0,
                             "accessibility_deleted": 0, "video_files_deleted": 0, "audio_files_deleted": 0})

    async def fixture_reset(request: Request):
        """Sample capture only: put back every moment (after a demo's forget) and resume recording."""
        if not authorized(request):
            return JSONResponse({"error": "unauthorized"}, status_code=403)
        moments[:] = [dict(m) for m in original]
        state.update(screen_paused=False, audio_running=True)
        return JSONResponse({"moments": len(moments)})

    # Frames: tests change these. `pending` frame ids answer 503 privacy_pending (as the real service does until its image
    # privacy check has run); `moved` maps a frame id to another capture time (an id reused after a database switch).
    frames = {"pending": set(), "moved": {}, "served": 0}

    def screen(frame_id: int) -> dict | None:
        return next((m for m in moments if m["id"] == frame_id and m["type"] == "OCR"), None)

    def not_found(frame_id: int) -> JSONResponse:
        return JSONResponse({"error": "Frame not found", "frame_id": frame_id}, status_code=404)

    async def frame_metadata(request: Request):
        if not authorized(request):
            return JSONResponse({"error": "unauthorized"}, status_code=403)
        fid = request.path_params["frame_id"]
        m = screen(fid)
        if m is None:
            return not_found(fid)
        ts = frames["moved"].get(fid, m["ts"])
        return JSONResponse({"frame_id": fid, "timestamp": ts.isoformat().replace("+00:00", "Z")})

    async def frame_image(request: Request):
        if not authorized(request):
            return JSONResponse({"error": "unauthorized"}, status_code=403)
        fid = request.path_params["frame_id"]
        width = FRAME_W
        if request.url.path.endswith("/thumbnail"):
            raw = request.query_params.get("width", "384")
            width = int(raw) if raw.isdigit() else 0
            if not 64 <= width <= 1920:
                return JSONResponse({"error": "width must be between 64 and 1920", "frame_id": fid}, status_code=400)
        m = screen(fid)
        if m is None:
            return not_found(fid)
        if fid in frames["pending"]:
            return JSONResponse({"error": "Image privacy processing is pending", "code": "privacy_pending", "retryable": True}, status_code=503)
        frames["served"] += 1
        return Response(sample_frame(m, width), media_type="image/svg+xml", headers={"Cache-Control": "private, no-cache"})

    app = Starlette(routes=[
        Route("/fixture/reset", fixture_reset, methods=["POST"]),
        Route("/data/delete-range", delete_range, methods=["POST"]),
        Route("/frames/{frame_id:int}/metadata", frame_metadata), Route("/frames/{frame_id:int}/thumbnail", frame_image),
        Route("/frames/{frame_id:int}", frame_image),
        Route("/health", health), Route("/search", search),
        Route("/vision/device/status", vision_status), Route("/vision/device/stop", vision_control, methods=["POST"]),
        Route("/vision/device/start", vision_control, methods=["POST"]),
        Route("/audio/device/status", audio_status), Route("/audio/stop", audio_control, methods=["POST"]),
        Route("/audio/start", audio_control, methods=["POST"]),
        sample_transcription_route(authorized),  # voice answers: the sample transcript (memoryd/voice_sample.py)
    ])
    app.state.recording = state  # tests read and change it
    app.state.frames = frames
    return app
