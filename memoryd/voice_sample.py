"""The sandbox's side of voice answers (memoryd/voice.py): the sample transcript and sample fill (written by hand), and the sample capture
service's transcription route.

Kept apart from voice.py so the sample capture service (fixture_capture.py) needs nothing of the Control API.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from .config import REPO_ROOT

ROUTE = "/v1/audio/transcriptions"  # the capture service's transcription route
SAMPLE_FILE = REPO_ROOT / "fixtures" / "voice_sample.json"


def load_sample(path: Path = SAMPLE_FILE) -> dict:
    """{"transcript", "workflow_title", "fill": {"answers": [...]}}: invented, and marked so in the transcript's first words."""
    return json.loads(path.read_text(encoding="utf-8"))


def multipart_fields(content_type: str, body: bytes) -> dict[str, bytes]:
    """The fields of a multipart/form-data body, parsed in memory (the stand-in writes nothing to disk either)."""
    m = re.search(r'boundary="?([^";]+)"?', content_type)
    if not m:
        return {}
    fields: dict[str, bytes] = {}
    for part in body.split(b"--" + m.group(1).encode()):
        head, sep, data = part.partition(b"\r\n\r\n")
        name = re.search(rb'name="([^"]*)"', head) if sep else None
        if name:
            fields.setdefault(name.group(1).decode("utf-8", "replace"), data[:-2] if data.endswith(b"\r\n") else data)
    return fields


def sample_transcription_route(authorized) -> Route:
    """The sample capture service's transcription route: the real one's request and answers, and for any recording the
    fixed sample transcript.

    Tests set `app.state.voice = {"mode": "absent" | "not_ready" | "ok"}` and read `received` (each recording's size
    and SHA-256, never its bytes)."""
    transcript = load_sample()["transcript"] if SAMPLE_FILE.exists() else "Sample transcript."

    async def transcriptions(request: Request):
        state = getattr(request.app.state, "voice", None)
        if not isinstance(state, dict):
            state = request.app.state.voice = {}
        state.setdefault("mode", "ok")
        received = state.setdefault("received", [])
        if state["mode"] == "absent":  # an older capture service, built without the route
            return JSONResponse({"error": "Not Found"}, status_code=404)
        if not authorized(request):
            return JSONResponse({"error": "unauthorized: API access requires authentication."}, status_code=403)
        ctype = request.headers.get("content-type", "")
        fields = multipart_fields(ctype, await request.body()) if ctype.startswith("multipart/form-data") else {}
        if "file" not in fields:
            return JSONResponse({"error": {"message": "missing required field 'file'", "type": "invalid_request_error"}}, status_code=400)
        audio = fields["file"]
        if not audio:
            return JSONResponse({"error": {"message": "uploaded file is empty", "type": "invalid_request_error"}}, status_code=400)
        if state["mode"] == "not_ready":  # what the real service answers while its engine is starting or turned off
            return JSONResponse({"error": {"message": "transcription engine not ready yet", "type": "invalid_request_error"}}, status_code=503)
        received.append({"bytes": len(audio), "sha256": hashlib.sha256(audio).hexdigest()})
        return JSONResponse({"text": transcript})

    return Route(ROUTE, transcriptions, methods=["POST"])
