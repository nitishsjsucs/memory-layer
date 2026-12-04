"""Voice answers: the owner speaks, the capture service on this Mac transcribes, one `ask` call maps the transcript onto
the workflow's open questions, and memoryd keeps only answers it can check. Nothing is saved until the owner's Save."""

from __future__ import annotations

import json
import os
import tempfile
import time
import uuid
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from memoryd.config import Settings
from memoryd.fixture_capture import WEEK_FIXTURE
from memoryd.runtime import build_runtime
from memoryd.server import build_app
from memoryd.voice import MAX_AUDIO_BYTES, VoiceError, check_answers, engine_of, find_quote
from memoryd.voice_sample import load_sample

from .conftest import NOW, fixture_capture

CONSOLE = "mlc_voice_console"
SAMPLE = load_sample()


def make(tmp_path, monkeypatch, demo: bool = False):
    monkeypatch.delenv("MEMORYLAYER_POLICY", raising=False)
    s = Settings(home=tmp_path, host="127.0.0.1", port=7341, capture_url="http://capture", capture_key="k", notify=False, demo=demo)
    rt = build_runtime(s, clock=lambda: NOW, capture=fixture_capture(extra=(WEEK_FIXTURE,)))
    c = TestClient(build_app(rt, CONSOLE), base_url="http://127.0.0.1:7341")
    c.headers["Authorization"] = f"Bearer {CONSOLE}"
    rt.ingest_now()
    rt.demo_replay_workflows(0.0)  # the recorded agent run: three workflows with open questions
    assert rt.agents.wait(60)["state"] == "complete"
    return c, rt


def refund(rt) -> dict:
    return next(w for w in rt.catalog.workflows() if w["title"] == SAMPLE["workflow_title"])


def stand_in(rt) -> dict:
    """The sample capture service's transcription state (what it received; which way it answers)."""
    app = rt.capture._http.app
    if not isinstance(getattr(app.state, "voice", None), dict):
        app.state.voice = {}
    return app.state.voice


class Scripted:
    """Stands in for the model: returns `answers` and records what it was sent and the receipt log at that moment."""

    def __init__(self, rt, answers):
        self.rt, self.answers, self.calls = rt, answers, []

    def __call__(self, system, user, schema, model):
        self.calls.append({"system": system, "user": user, "model": model, "last_receipt": self.rt.ledger.receipts.read(1)[-1]})
        return {"answers": self.answers(user) if callable(self.answers) else self.answers}


@pytest.fixture
def api(tmp_path, monkeypatch):
    return make(tmp_path, monkeypatch)


# ---------------------------------------------------------------------------------------------- the check
def test_an_answer_whose_quote_is_not_in_the_transcript_is_dropped(api):
    c, rt = api
    w = refund(rt)
    q1, q2, q3 = w["openQuestions"]
    heard = "Okay. The Notion rule is live now, it's not a draft anymore. After I reply I close the ticket."
    rt.voice.model_call = Scripted(rt, [
        {"question": q1, "answer": "It is live.", "quote": "the notion rule is live   now, it’s not a draft anymore"},  # case, spacing, curly quote
        {"question": q2, "answer": "Never denied.", "quote": "I never deny a refund."},  # made up
        {"question": q3, "answer": "Closed.", "quote": "close the tick"},  # not whole words
    ])
    out = c.post(f"/v1/workflows/{w['id']}/voice/fill", json={"transcript": heard}).json()
    assert [a["question"] for a in out["answers"]] == [q1]
    assert out["answers"][0]["quote"] == "The Notion rule is live now, it's not a draft anymore"  # the transcript's own words
    assert out["offered"] == 3 and out["dropped"] == {"total": 2, "reasons": {"quote_not_in_transcript": 2}}


def test_an_answer_to_a_question_that_is_not_open_is_dropped(api):
    c, rt = api
    w = refund(rt)
    q1, q2, q3 = w["openQuestions"]
    stage_q = next(q for s in w["stages"] for q in s.get("openQuestions") or [])
    other = next(x for x in rt.catalog.workflows() if x["id"] != w["id"])["openQuestions"][0]
    heard = "The Notion rule is live now. Refunds are denied when the order is older than a year. We close the ticket."
    rt.voice.model_call = drv = Scripted(rt, [
        {"question": q1, "answer": "Live.", "quote": "The Notion rule is live now."},
        {"question": "Do you like refunds?", "answer": "Yes.", "quote": "We close the ticket."},  # invented question
        {"question": stage_q, "answer": "Live.", "quote": "The Notion rule is live now."},  # a step's question, not the panel's
        {"question": other, "answer": "Denied.", "quote": "Refunds are denied"},  # another workflow's question
        {"question": q3, "answer": "Closed.", "quote": "We close the ticket."},  # open, but not asked: the owner typed it
        {"question": q1, "answer": "Again.", "quote": "The Notion rule is live now."},  # one answer per question
    ])
    # The owner had typed an answer to q3, so the console asks only about q1 and q2: q3 is never sent.
    out = c.post(f"/v1/workflows/{w['id']}/voice/fill", json={"transcript": heard, "questions": [q1, q2, "Not a question"]}).json()
    assert out["questions"] == [q1, q2] and q3 not in drv.calls[0]["user"]
    assert [a["question"] for a in out["answers"]] == [q1]
    assert out["dropped"] == {"total": 5, "reasons": {"not_an_open_question": 4, "duplicate": 1}}


def test_the_check_refuses_a_malformed_answer_and_keeps_the_transcripts_words():
    qs = ["Is it live?"]
    with pytest.raises(VoiceError) as e:
        check_answers({"answers": "yes"}, qs, "It is live.")
    assert e.value.code == "fill_failed"
    kept, dropped = check_answers({"answers": [{"question": " is  it LIVE? ", "answer": " Yes ", "quote": '"it is live"'}, "x"]}, qs, "Yes, it is live.")
    assert kept == [{"question": "Is it live?", "answer": "Yes", "quote": "it is live"}]
    assert dropped == {"total": 1, "reasons": {"malformed": 1}}
    assert find_quote("es, it", "Yes, it is live.") is None and find_quote("", "x") is None


# ---------------------------------------------------------------------------------------------- the recording
def _files_holding(marker: bytes, roots: list[Path], since: float) -> list[str]:
    hits = []
    for root in roots:
        for dirpath, _, names in os.walk(root):
            for n in names:
                p = Path(dirpath) / n
                try:
                    st = p.stat()
                    if st.st_mtime >= since and st.st_size < 64 * 1024 * 1024 and marker in p.read_bytes():
                        hits.append(str(p))
                except OSError:
                    continue
    return hits


def test_the_recording_reaches_the_capture_service_and_is_on_no_disk_afterwards(api, tmp_path):
    c, rt = api
    w = refund(rt)
    marker = f"ML-VOICE-{uuid.uuid4().hex}".encode()
    audio = b"\x1aE\xdf\xa3 webm-ish " + marker + os.urandom(4096) + marker
    since = time.time() - 1
    r = c.post(f"/v1/voice/transcribe?workflow={w['id']}", content=audio, headers={"Content-Type": "audio/webm;codecs=opus"})
    assert r.status_code == 200 and r.headers["cache-control"].startswith("no-store")
    assert r.json()["transcript"] == SAMPLE["transcript"] and r.json()["sample"] is True
    import hashlib

    assert stand_in(rt)["received"] == [{"bytes": len(audio), "sha256": hashlib.sha256(audio).hexdigest()}]
    receipt = rt.ledger.receipts.read(1)[-1]
    assert receipt["tool"] == "voice_transcribe" and receipt["audio"] == {"bytes": len(audio), "type": "audio/webm"}
    assert receipt["workflow_id"] == w["id"] and receipt["released"] == [] and receipt["sent_to"] == "capture_service"
    assert marker.decode() not in json.dumps(receipt)
    # memoryd's data folder (ledger, index, catalog, everything) and the temp folder hold none of it
    assert _files_holding(marker, [tmp_path, Path(tempfile.gettempdir())], since) == []
    assert not hasattr(rt.voice, "audio") and marker not in json.dumps(rt.voice.__dict__, default=str).encode()


def test_an_oversized_or_non_audio_upload_is_refused_and_nothing_is_sent(api):
    c, rt = api
    before = rt.ledger.receipts.count()
    big = c.post("/v1/voice/transcribe", content=b"x" * (MAX_AUDIO_BYTES + 1), headers={"Content-Type": "audio/webm"})
    assert big.status_code == 413 and big.json()["code"] == "too_large" and "8 MB" in big.json()["error"]
    text = c.post("/v1/voice/transcribe", content=b"<html>", headers={"Content-Type": "text/html"})
    assert text.status_code == 415 and text.json()["code"] == "bad_type"
    empty = c.post("/v1/voice/transcribe", content=b"", headers={"Content-Type": "audio/webm"})
    assert empty.status_code == 400 and empty.json()["code"] == "empty"
    assert stand_in(rt).get("received", []) == [] and rt.ledger.receipts.count() == before


def test_a_missing_transcription_engine_is_refused_with_a_clear_message(api):
    c, rt = api
    stand_in(rt)["mode"] = "not_ready"
    r = c.post("/v1/voice/transcribe", content=b"audio", headers={"Content-Type": "audio/ogg"})
    assert r.status_code == 503 and r.json()["code"] == "no_transcription"
    assert "transcription engine is not ready" in r.json()["error"]
    stand_in(rt)["mode"] = "absent"  # a capture service built without the route
    st = c.get("/v1/voice").json()
    assert st["available"] is False and st["code"] == "no_transcription" and "no transcription route" in st["problem"]
    r = c.post("/v1/voice/transcribe", content=b"audio", headers={"Content-Type": "audio/ogg"})
    assert r.status_code == 503 and "no transcription route" in r.json()["error"]
    stand_in(rt)["mode"] = "ok"
    assert c.get("/v1/voice").json()["available"] is True


def _store(home: Path, settings: dict) -> None:
    (home / "capture").mkdir(exist_ok=True)
    (home / "capture" / "store.bin").write_text(json.dumps({"settings": settings, "user": {"token": "not-read"}}))


def test_the_owner_is_told_where_the_audio_goes_and_a_cloud_engine_is_never_sent_a_recording(api, tmp_path):
    c, rt = api
    st = c.get("/v1/voice").json()
    assert st["sample"] is True and "invented transcript" in st["notice"]
    rt.voice.is_sample = lambda: False  # as against the real capture service
    st = c.get("/v1/voice").json()
    assert st["available"] is True and st["engine"]["local"] is None and "cannot tell" in st["notice"]
    _store(tmp_path, {"audioTranscriptionEngine": "whisper-large-v3-turbo-quantized"})
    st = c.get("/v1/voice").json()
    assert st["engine"] == {"name": "whisper-large-v3-turbo-quantized", "local": True} and "runs on this Mac" in st["notice"]
    _store(tmp_path, {"audioTranscriptionEngine": "deepgram"})
    st = c.get("/v1/voice").json()
    assert st["available"] is False and st["code"] == "cloud_engine" and "would leave" in st["problem"]
    r = c.post("/v1/voice/transcribe", content=b"audio", headers={"Content-Type": "audio/webm"})
    assert r.status_code == 400 and r.json()["code"] == "cloud_engine"
    _store(tmp_path, {"audioTranscriptionEngine": "disabled"})
    assert c.post("/v1/voice/transcribe", content=b"audio", headers={"Content-Type": "audio/webm"}).json()["code"] == "no_transcription"
    assert stand_in(rt).get("received", []) == []


def test_the_engine_is_read_from_the_capture_services_settings_only(tmp_path):
    assert engine_of(tmp_path / "capture")["local"] is None
    _store(tmp_path, {"audioTranscriptionEngine": "parakeet"})
    assert engine_of(tmp_path / "capture") == {"name": "parakeet", "local": True}
    _store(tmp_path, {"audioTranscriptionEngine": "openai-compatible", "openaiCompatibleEndpoint": "http://127.0.0.1:8080/v1"})
    assert engine_of(tmp_path / "capture")["local"] is True
    _store(tmp_path, {"audioTranscriptionEngine": "openai-compatible", "openaiCompatibleEndpoint": "https://speech.example.com/v1"})
    assert engine_of(tmp_path / "capture") == {"name": "openai-compatible", "local": False, "host": "speech.example.com"}
    _store(tmp_path, {"audioTranscriptionEngine": "vendor-cloud"})
    assert engine_of(tmp_path / "capture")["local"] is False
    _store(tmp_path, {"audioTranscriptionEngine": "something-new"})
    assert engine_of(tmp_path / "capture")["local"] is None
    (tmp_path / "capture" / "store.bin").write_bytes(b"SPSTORE1\x00encrypted")
    assert engine_of(tmp_path / "capture")["local"] is None and "encrypted" in engine_of(tmp_path / "capture")["why"]


# ---------------------------------------------------------------------------------------------- the fill
def test_the_fill_receipt_is_written_before_the_model_call_and_holds_no_text(api):
    c, rt = api
    w = refund(rt)
    q1 = w["openQuestions"][0]
    heard = "The Notion rule is live now and finance is not asked. My card is 4242 4242 4242 4242 by the way."
    rt.voice.model_call = drv = Scripted(rt, [{"question": q1, "answer": "Live.", "quote": "The Notion rule is live now"}])
    out = c.post(f"/v1/workflows/{w['id']}/voice/fill", json={"transcript": heard}).json()
    [call] = drv.calls
    receipt = call["last_receipt"]  # already in the ledger when the model was called
    assert receipt["seq"] == out["receipt_id"] == rt.ledger.receipts.count()
    assert receipt["tool"] == "voice_fill" and receipt["client_id"] == "owner" and receipt["workflow_id"] == w["id"]
    assert receipt["sent_to_model"] is True and receipt["model"] == "haiku" == call["model"]
    d = receipt["derived_from"]
    assert d["questions"] == 3 and d["question_chars"] == sum(len(q) for q in w["openQuestions"])
    assert d["transcript_chars"] == len(heard.replace("4242 4242 4242 4242", "[CARD]")) and d["masked"] == {"CARD": 1}
    assert d["chars"] == len(call["user"]) and receipt["released"] and all(x["chars"] == 0 for x in receipt["released"])
    text = json.dumps(receipt)
    for words in ("Notion rule is live", "4242", "partial refunds", "ticket closed"):
        assert words not in text
    # the model saw the masked transcript; the card number never left
    assert "4242" not in call["user"] and "[CARD]" in call["user"] and out["masked"] == {"CARD": 1}
    assert [a["question"] for a in out["answers"]] == [q1]


def test_a_failed_model_call_keeps_its_receipt_and_says_so(api):
    c, rt = api
    w = refund(rt)

    def broken(system, user, schema, model):
        raise RuntimeError("Claude Code failed: offline")

    rt.voice.model_call = broken
    before = rt.ledger.receipts.count()
    r = c.post(f"/v1/workflows/{w['id']}/voice/fill", json={"transcript": "The Notion rule is live now."})
    assert r.status_code == 502 and r.json()["code"] == "fill_failed" and "Your words are kept" in r.json()["error"]
    assert rt.ledger.receipts.count() == before + 1  # the text had left once the model started
    assert c.post(f"/v1/workflows/{w['id']}/voice/fill", json={"transcript": "  "}).json()["code"] == "empty"
    assert c.post(f"/v1/workflows/{w['id']}/voice/fill", json={"transcript": "x" * 24_001}).json()["code"] == "transcript_too_long"
    assert c.post(f"/v1/workflows/{w['id']}/voice/fill", json={"transcript": "x", "model": "gpt"}).status_code == 400
    assert c.post("/v1/workflows/wf-nope/voice/fill", json={"transcript": "x"}).status_code == 404
    assert rt.ledger.receipts.count() == before + 1


def test_nothing_is_saved_without_the_owners_save(api):
    c, rt = api
    w = refund(rt)
    q1 = w["openQuestions"][0]
    rt.voice.model_call = Scripted(rt, [{"question": q1, "answer": "It is live.", "quote": "the Notion rule is live"}])
    before = rt.catalog.read()["revision"]
    t = c.post("/v1/voice/transcribe", content=b"audio", headers={"Content-Type": "audio/webm"}).json()
    f = c.post(f"/v1/workflows/{w['id']}/voice/fill", json={"transcript": "Yes, the Notion rule is live."}).json()
    assert t["transcript"] and f["answers"]
    after = refund(rt)
    assert rt.catalog.read()["revision"] == before and after.get("userCorrection") == w.get("userCorrection")
    assert "Notion rule is live" not in (rt.settings.home / "workflows" / "catalog.json").read_text()
    # The owner presses Save: the reviewed answer goes through the existing answers path, exactly as a typed one.
    saved = c.post(f"/v1/workflows/{w['id']}/correct", json={"correction": None, "answers": [
        {"question": a["question"], "answer": a["answer"]} for a in f["answers"]]}).json()["workflow"]
    assert "It is live." in saved["userCorrection"] and rt.catalog.read()["revision"] == before + 1
    assert "Yes, the Notion rule is live." not in (rt.settings.home / "workflows" / "catalog.json").read_text()


# ---------------------------------------------------------------------------------------------- the sandbox
def test_the_sandbox_route_returns_the_sample_transcript_and_the_recorded_fill(tmp_path, monkeypatch):
    c, rt = make(tmp_path, monkeypatch, demo=True)
    w = refund(rt)

    def never(*a):
        raise AssertionError("the sandbox's recorded fill must stand in for the model")

    rt.voice.model_call = never
    out = c.post("/v1/demo/voice/transcribe", json={"workflow_id": w["id"]}).json()
    assert out["transcript"] == SAMPLE["transcript"] and out["transcript"].startswith("Sample transcript, invented")
    assert out["sample"] is True and len(stand_in(rt)["received"]) == 1
    fill = out["fill"]
    assert fill["recorded"] is True and fill["offered"] == 3
    assert [a["question"] for a in fill["answers"]] == [w["openQuestions"][0], w["openQuestions"][2]]
    assert fill["dropped"] == {"total": 1, "reasons": {"quote_not_in_transcript": 1}}
    receipt = rt.ledger.receipts.get(fill["receipt_id"])
    assert receipt["reason"] == "recorded_fill" and receipt["sent_to_model"] is False and receipt["released"] == []
    assert "nothing was sent" in receipt["note"]
    # the same transcript through the console's own route gets the same recorded fill
    again = c.post(f"/v1/workflows/{w['id']}/voice/fill", json={"transcript": out["transcript"]}).json()
    assert again["answers"] == fill["answers"] and again["recorded"] is True
    # without a workflow, the sample recording is only transcribed
    assert "fill" not in c.post("/v1/demo/voice/transcribe", json={}).json()
    assert refund(rt).get("userCorrection") == w.get("userCorrection")


def test_voice_routes_need_the_console_token_and_the_demo_route_exists_only_in_the_sandbox(api):
    c, rt = api
    anon = TestClient(c.app, base_url="http://127.0.0.1:7341")
    w = refund(rt)
    for method, path in [("GET", "/v1/voice"), ("POST", "/v1/voice/transcribe"), ("POST", f"/v1/workflows/{w['id']}/voice/fill")]:
        assert anon.request(method, path).status_code == 401, path
    assert c.post("/v1/demo/voice/transcribe", json={}).status_code in (404, 405)
    assert stand_in(rt).get("received", []) == []
