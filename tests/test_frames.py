"""Frames: the screenshot behind a moment and behind each workflow step, for the owner only (promise 5).

Through the real Starlette app and the sandbox's stand-in capture service, which draws a sample frame for each sample
screen moment. Checks the gate around the pixels (console token, a moment memory still holds, the capture service's own
time for the frame), the states the console shows, that nothing an agent, a model or a team share reads ever carries a
frame, the owner's saved frame order, and that Forget leaves no image bytes behind.
"""

from __future__ import annotations

import base64
import json
from datetime import timedelta
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from memoryd.capture import CaptureClient, CaptureError, frame_id_of
from memoryd.config import REPO_ROOT, Settings
from memoryd.fixture_capture import WEEK_FIXTURE, build_fixture_app
from memoryd.frames import FrameError, Frames, safe_svg
from memoryd.runtime import build_runtime
from memoryd.server import build_app
from memoryd.workflows import frame_layout
from memoryd.workflows.agents import NAMES, client_id

from . import test_workflows as tw
from .conftest import KEY, NOW, fixture_capture

CONSOLE = "mlc_frames_console"
WF = "workflow_mapping"


def make(home: Path, *, demo: bool = True, policy: bool = False):
    """A sandbox memoryd (demo: the stand-in's SVG sample frames are accepted) on the sample day and week."""
    if policy:  # its own copy of the policy, so a test can change exclusions or retention while it runs
        home.mkdir(parents=True, exist_ok=True)
        (home / "policy.yaml").write_text((REPO_ROOT / "policy" / "policy.yaml").read_text(encoding="utf-8"), encoding="utf-8")
    s = Settings(home=home, host="127.0.0.1", port=7341, capture_url="http://capture", capture_key="k", notify=False, demo=demo)
    clock = {"now": NOW}
    cap = fixture_capture(now=NOW, extra=(WEEK_FIXTURE,))
    rt = build_runtime(s, clock=lambda: clock["now"], capture=cap)
    rt.ingest_now()
    c = TestClient(build_app(rt, CONSOLE), base_url="http://127.0.0.1:7341")
    c.headers["Authorization"] = f"Bearer {CONSOLE}"
    return rt, c, cap._http.app.state.frames, clock


@pytest.fixture
def box(tmp_path, monkeypatch):
    monkeypatch.delenv("MEMORYLAYER_POLICY", raising=False)
    return make(tmp_path)


def screen_moment(c, q: str = "webhook"):
    return next(m for m in c.get("/v1/search", params={"q": q, "source": "screen"}).json()["results"])


def thumb(c, ref: str, **kw):
    return c.get(f"/v1/frames/{ref}/thumbnail", **kw)


# ---------------------------------------------------------------------------------------------- the route
def test_the_owner_sees_a_moments_frame_and_nobody_else_does(box):
    rt, c, _, _ = box
    m = screen_moment(c)
    r = thumb(c, m["ref"], params={"width": 320})
    assert r.status_code == 200 and r.headers["content-type"] == "image/svg+xml"
    assert b"Sample frame" in r.content and b'width="320"' in r.content and safe_svg(r.content)
    # the browser keeps no copy, another site cannot embed it, and opened on its own it runs nothing
    assert "no-store" in r.headers["cache-control"] and r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["cross-origin-resource-policy"] == "same-origin" and "sandbox" in r.headers["content-security-policy"]
    full = c.get(f"/v1/frames/{m['ref']}")
    assert full.status_code == 200 and b'width="1280"' in full.content
    # no token, an agent's token, a stale console token: refused, and no pixels in the refusal
    anon = TestClient(c.app, base_url="http://127.0.0.1:7341")
    agent = rt.clients.mint("cursor", "Cursor")
    for path in (f"/v1/frames/{m['ref']}", f"/v1/frames/{m['ref']}/thumbnail"):
        for headers in ({}, {"Authorization": f"Bearer {agent}"}, {"Authorization": "Bearer mlc_old"}):
            r = anon.get(path, headers=headers)
            assert r.status_code == 401 and b"svg" not in r.content and "no-store" in r.headers["cache-control"], (path, headers)
    # agents have no other way in: /mcp has no frame tool (see test_no_agent_model_or_share_ever_gets_a_frame)


def test_unknown_malformed_and_frameless_references_are_refused(box):
    rt, c, _, _ = box
    assert thumb(c, "frame:999999").json()["code"] == "no_moment" and thumb(c, "frame:999999").status_code == 404
    assert thumb(c, "nope").status_code == 400 and thumb(c, "nope").json()["code"] == "bad_ref"
    m = screen_moment(c)
    assert thumb(c, m["ref"], params={"width": 10}).status_code == 400
    audio = c.get("/v1/search", params={"source": "audio"}).json()["results"][0]
    r = thumb(c, audio["ref"])
    assert r.status_code == 404 and r.json()["code"] == "no_frame"  # heard, not seen: the console says so


def test_a_frame_whose_capture_time_differs_from_the_moment_is_refused(box):
    """Ids can be reused after the capture service switches databases: a frame is shown only for its own moment."""
    rt, c, frames, _ = box
    m = screen_moment(c)
    fid = frame_id_of(m["ref"])
    held = rt.index.moments_by_refs([m["ref"]])[m["ref"]]
    frames["moved"][fid] = held.ts + timedelta(seconds=1)
    served = frames["served"]
    r = thumb(c, m["ref"])
    assert r.status_code == 404 and r.json()["code"] == "frame_mismatch" and b"svg" not in r.content
    assert frames["served"] == served  # memoryd did not even ask for the pixels
    frames["moved"][fid] = held.ts + timedelta(microseconds=1)  # exact means exact
    assert thumb(c, m["ref"]).json()["code"] == "frame_mismatch"
    del frames["moved"][fid]
    assert thumb(c, m["ref"]).status_code == 200


def test_privacy_pending_reaches_the_console_as_its_own_state(box):
    rt, c, frames, _ = box
    m = screen_moment(c)
    frames["pending"].add(frame_id_of(m["ref"]))
    for r in (thumb(c, m["ref"]), c.get(f"/v1/frames/{m['ref']}")):
        assert r.status_code == 503 and r.json() == {"error": "Still being checked for private content.", "code": "privacy_pending"}
    frames["pending"].clear()
    assert thumb(c, m["ref"]).status_code == 200


def test_a_forgotten_moments_frame_is_refused_even_while_the_capture_service_still_has_it(box):
    rt, c, frames, _ = box
    m = screen_moment(c)
    fid = frame_id_of(m["ref"])
    capture = rt.capture._http
    assert capture.get(f"/frames/{fid}/thumbnail").status_code == 200
    ts = rt.index.moments_by_refs([m["ref"]])[m["ref"]].ts
    assert c.post("/v1/forget", json={"from": (ts - timedelta(seconds=1)).isoformat(), "to": (ts + timedelta(seconds=1)).isoformat()}).status_code == 200
    assert capture.get(f"/frames/{fid}/thumbnail").status_code == 404  # the stand-in deleted its own copy too
    assert capture.get(f"/frames/{fid}/metadata").status_code == 404
    capture.post("/fixture/reset")  # now the capture service holds it again; memory does not
    assert capture.get(f"/frames/{fid}/thumbnail").status_code == 200
    for r in (thumb(c, m["ref"]), c.get(f"/v1/frames/{m['ref']}")):
        assert r.status_code == 404 and r.json()["code"] == "no_moment" and b"svg" not in r.content


def test_a_new_exclusion_or_expiry_stops_a_frame_before_the_next_ingest_pass(tmp_path, monkeypatch):
    monkeypatch.delenv("MEMORYLAYER_POLICY", raising=False)
    rt, c, _, clock = make(tmp_path, policy=True)
    m = next(x for x in c.get("/v1/search", params={"q": "stripe", "source": "screen"}).json()["results"] if "stripe.com" in (x["url"] or ""))
    assert thumb(c, m["ref"]).status_code == 200
    tw.edit_policy(rt, "      - venmo.com\n", "      - venmo.com\n      - stripe.com\n")
    assert rt.index.moments_by_refs([m["ref"]])  # not purged yet (the next ingest pass does that) ...
    assert thumb(c, m["ref"]).json()["code"] == "no_moment"  # ... but the live rules already refuse its frame
    rt.ingest_now()
    assert not rt.index.moments_by_refs([m["ref"]]) and thumb(c, m["ref"]).json()["code"] == "no_moment"
    other = screen_moment(c, "webhook")
    assert thumb(c, other["ref"]).status_code == 200
    tw.edit_policy(rt, "retention_days: 30", "retention_days: 3")
    clock["now"] = NOW + timedelta(days=4)
    assert rt.index.moments_by_refs([other["ref"]])  # retention has not run yet ...
    assert thumb(c, other["ref"]).json()["code"] == "no_moment"  # ... but its frame is already refused


def test_only_plain_images_are_accepted_from_the_real_capture_service(tmp_path, monkeypatch):
    """Outside the sandbox only JPEG, PNG and WebP pass, at most 16 MB (4 MB for a thumbnail); an SVG never does."""
    monkeypatch.delenv("MEMORYLAYER_POLICY", raising=False)
    rt, c, _, _ = make(tmp_path, demo=False)
    m = screen_moment(c)
    r = thumb(c, m["ref"])
    assert r.status_code == 502 and r.json()["code"] == "capture_error" and b"<svg" not in r.content

    class Fake:
        def __init__(self, ctype, body):
            self.ctype, self.body = ctype, body

        def frame_time(self, fid):
            return rt.index.moments_by_refs([m["ref"]])[m["ref"]].ts

        def frame_image(self, fid, *, width, types, limit):
            if self.ctype not in types:
                raise CaptureError("refused type")
            return self.body, self.ctype

    def get(ctype, body, sample=False):
        return Frames(rt.index, Fake(ctype, body), rt.policy, rt.clock, sample_frames=sample).get(m["ref"], width=384)

    assert get("image/jpeg", b"\xff\xd8\xff\xe0jpeg").content_type == "image/jpeg"
    with pytest.raises(FrameError):
        get("text/html", b"<html>")
    with pytest.raises(FrameError) as e:  # even in the sandbox, an SVG that could do more than draw is refused
        get("image/svg+xml", b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>', sample=True)
    assert e.value.code == "capture_error"


def test_the_capture_client_reads_at_most_the_limit_and_never_a_nearby_frame():
    from starlette.applications import Starlette
    from starlette.responses import Response
    from starlette.routing import Route

    asked = []

    async def image(request):
        asked.append(dict(request.query_params))
        return Response(b"\xff" * 5000, media_type="image/jpeg")

    app = Starlette(routes=[Route("/frames/{fid:int}", image), Route("/frames/{fid:int}/thumbnail", image)])
    client = CaptureClient("http://capture", KEY, http=TestClient(app, base_url="http://capture"))
    assert client.frame_image(7, width=None, types=("image/jpeg",), limit=5000)[1] == "image/jpeg"
    with pytest.raises(CaptureError):
        client.frame_image(7, width=200, types=("image/jpeg",), limit=4999)
    with pytest.raises(CaptureError):
        client.frame_image(7, width=None, types=("image/png",), limit=10_000)
    assert all(a["fallback"] == "false" for a in asked) and asked[1]["width"] == "200"


# ---------------------------------------------------------------------------------------------- workflows
def published_box(tmp_path, monkeypatch):
    monkeypatch.delenv("MEMORYLAYER_POLICY", raising=False)
    rt, c, frames, clock = make(tmp_path)
    tw.run_cycle(rt, [tw.refund_payload, tw.release_payload], tamper=False)
    return rt, c, frames, clock


def refund(rt) -> dict:
    return next(w for w in rt.catalog.workflows() if w["title"] == "Handle a refund request")


def test_each_step_shows_the_frames_of_its_verified_evidence(tmp_path, monkeypatch):
    rt, c, _, _ = published_box(tmp_path, monkeypatch)
    w = c.get(f"/v1/workflows/{refund(rt)['id']}").json()["workflow"]
    for s in w["stages"]:
        refs = [e["ref"] for e in s["evidence"] if frame_id_of(e["ref"]) is not None]
        assert refs
        for ref in refs:
            r = thumb(c, ref)
            assert r.status_code == 200 and b"Sample frame" in r.content


def test_the_owners_frame_order_survives_an_agent_republish_and_loses_what_forget_removed(tmp_path, monkeypatch):
    rt, c, _, _ = published_box(tmp_path, monkeypatch)
    w = refund(rt)
    tw.review(rt, w["title"])
    w = refund(rt)
    refs = sorted(frame_layout.frame_refs(w))
    order, hidden = list(reversed(refs)), refs[:2]
    out = c.post(f"/v1/workflows/{w['id']}/edit", json={"expected_revision": w["revision"],
                                                         "frame_layout": {"order": order + ["frame:999999"], "hidden": hidden}})
    assert out.status_code == 200
    saved = out.json()["workflow"]
    assert saved["frameLayout"] == {"order": order, "hidden": hidden}  # a reference the workflow does not cite is dropped
    assert saved["reviewStatus"] == "reviewed" and not saved.get("reviewReset")  # presentation, not content
    assert c.get(f"/v1/workflows/{w['id']}").json()["workflow"]["frameLayout"] == saved["frameLayout"]
    bad = c.post(f"/v1/workflows/{w['id']}/edit", json={"expected_revision": saved["revision"], "frame_layout": {"order": "ax:1"}})
    assert bad.status_code == 400

    after = tw.republish(rt, w["id"], lambda p: p["stages"].reverse())  # the agents rewrite it, steps in another order
    assert after["frameLayout"] == {"order": order, "hidden": hidden}

    day = tw.at(-4, "00:00:00"), tw.at(-4, "23:59:59")
    doomed = {r for r, m in rt.index.moments_by_refs(refs).items() if day[0] <= m.ts <= day[1]}
    assert doomed and doomed < set(refs)
    rt.forget(*day)
    kept = rt.catalog.get(w["id"])["frameLayout"]
    assert kept["order"] == [r for r in order if r not in doomed] and kept["hidden"] == [r for r in hidden if r not in doomed]
    for path in (rt.catalog.path, rt.catalog.backup):  # every saved version and the backup too
        text = path.read_text()
        assert not any(json.dumps(r) in text for r in doomed), path.name
    for ref in doomed:
        assert thumb(c, ref).json()["code"] == "no_moment"
    clear = c.post(f"/v1/workflows/{w['id']}/edit", json={"expected_revision": rt.catalog.get(w["id"])["revision"], "frame_layout": None})
    assert "frameLayout" not in clear.json()["workflow"]


# ---------------------------------------------------------------------------------------------- promise 5
MARKERS = ("/v1/frames", "frameLayout", "Sample frame", "<svg", "image/svg", "image/jpeg", "data:image")
B64 = ("PHN2Zy", "/9j/", "iVBORw0KGgo")  # "<svg", a JPEG and a PNG, base64-encoded


def carries_a_frame(text: str, refs: set[str] = frozenset()) -> list[str]:
    raw = text.encode("utf-8", "surrogatepass")
    hits = [m for m in (*MARKERS, *B64) if m in text]
    hits += [repr(b) for b in (b"\xff\xd8\xff", b"\x89PNG") if b in raw]
    hits += [f"layout ref {r}" for r in refs if json.dumps(r) in text]
    return hits


def test_no_agent_model_or_share_ever_gets_a_frame(tmp_path, monkeypatch):
    """Every registered MCP tool, called over /mcp as outside agents and as the workflow agents, the drafting prompt and
    a team projection with every block on: none carries a frame route, the owner's frame layout or image bytes, even
    after the owner has looked at frames and arranged them."""
    from memoryd.team.projection import WORKFLOW_BLOCKS, project_workflow, render

    rt, c, _, _ = published_box(tmp_path, monkeypatch)
    tw.review(rt)
    w = refund(rt)
    refs = sorted(frame_layout.frame_refs(w))
    w = rt.catalog.edit(w["id"], {"expected_revision": w["revision"], "frame_layout": {"order": refs[::-1], "hidden": refs[:1]}})
    for ref in refs:  # the owner looked at every one of them
        assert thumb(c, ref).status_code == 200 and c.get(f"/v1/frames/{ref}").status_code == 200
    layout_refs = set(refs)

    outside = rt.clients.mint("claude_desktop", "Claude Desktop")
    for purpose in ("workflow_mapping", "coding_help", "meeting_recap", "call_prep"):
        pending = rt.gate.request_access(outside, purpose, "For the test")
        if pending.get("consent_id"):
            rt.ledger.consent.approve(pending["consent_id"], "7d", rt.clock())
    tokens = {"outside": outside, "cursor": rt.clients.mint("cursor", "Cursor"),
              **{t: rt.clients.mint(client_id(t), NAMES[t]) for t in ("discover", "deepen", "review", "maintain")}}
    purposes = list(rt.policy().purposes)
    wids = [x["id"] for x in rt.catalog.workflows()]
    drafts = list(((rt.catalog.read().get("agentWorkspace") or {}).get("drafts") or {}))

    def calls(name: str, schema: dict) -> list[dict]:
        """Arguments for one tool, from its schema: every purpose, every workflow, every read action."""
        props = set((schema or {}).get("properties") or {})
        if name == "workflow_workspace":
            return [{"action": "context"}, *({"action": "context", "workflow_id": i} for i in wids),
                    *({"action": "context", "draft_id": d} for d in drafts), {"action": "start"}]
        base: list[dict] = [{}]
        if "purpose" in props:
            base = [{"purpose": p} for p in purposes]
        out = []
        for a in base:
            a = dict(a)
            if "query" in props:
                a["query"] = "refund order webhook"
            if "time_range" in props:
                a["time_range"] = "last_7d"
            if "day" in props:
                a["day"] = "yesterday"
            if "workflow_id" in props:
                out += [{**a, "workflow_id": i} for i in wids]
                continue
            for k in set((schema or {}).get("required") or []) - set(a):
                a[k] = "x"  # a tool added later still gets called
            out.append(a)
        return out

    seen: dict[str, int] = {}
    with TestClient(c.app, base_url="http://127.0.0.1:7341") as mcp:
        def rpc(token, method, params):
            r = mcp.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
                         headers={"Authorization": f"Bearer {token}", "Accept": "application/json, text/event-stream"})
            assert r.status_code == 200, r.text
            return r.text

        # each caller has its own tool list: outside agents never see the workflow agents' workspace tool
        listed = {who: json.loads(rpc(tok, "tools/list", {}))["result"]["tools"] for who, tok in tokens.items()}
        assert {"search_memory", "get_workflow"} <= {t["name"] for t in listed["outside"]}
        assert "workflow_workspace" not in {t["name"] for t in listed["outside"]}
        assert "workflow_workspace" in {t["name"] for t in listed["review"]}
        tools = list({t["name"]: t for ts in listed.values() for t in ts}.values())
        assert not [t["name"] for t in tools if "frame" in t["name"].lower() or "image" in json.dumps(t).lower()]
        for t in tools:
            for args in calls(t["name"], t.get("inputSchema")):
                for who, tok in tokens.items():
                    if t["name"] not in {x["name"] for x in listed[who]}:
                        continue  # not on this caller's list (calling it anyway is refused and receipted, tested elsewhere)
                    raw = rpc(tok, "tools/call", {"name": t["name"], "arguments": args})
                    result = json.loads(raw)["result"]
                    body = result.get("structuredContent") or json.loads(result["content"][0]["text"])
                    body = body.get("result", body)
                    # (a bare moment reference may appear: the workflow agents read one in bottleneck evidence. It names a
                    # moment, carries no pixels, and only the console token can turn it into a frame.)
                    for text in (raw, json.dumps(body, ensure_ascii=False)):
                        assert not carries_a_frame(text), (t["name"], who, args, carries_a_frame(text))
                    released = body.get("decision") == "allow" or body.get("ok") is True or bool(body.get("workflow"))
                    seen[t["name"]] = seen.get(t["name"], 0) + released
    # the calls reached real content, not only refusals
    assert all(seen[n] for n in ("get_workflow", "find_workflows", "workflow_workspace", "search_memory", "reconstruct_day",
                                 "activity_summary", "recent_activity")), seen

    sent = []
    rt.drafts.model_call = lambda system, user, schema, model: sent.append(system + user) or {
        "name": "x", "description": "x", "instructions": "x", "title": "x", "summary": "x", "prerequisites": [], "steps": [],
        "exceptions": [], "completion": [], "questions": []}
    for kind in ("skill", "sop"):
        assert c.post(f"/v1/workflows/{w['id']}/draft", json={"kind": kind}).status_code == 200
    assert len(sent) == 2 and not [carries_a_frame(p, layout_refs) for p in sent if carries_a_frame(p, layout_refs)]

    shared = project_workflow(rt.catalog.owner_record(rt.catalog.get(w["id"])), {"blocks": {b.id: True for b in WORKFLOW_BLOCKS}})
    text = json.dumps(shared.content) + render(shared.content)
    assert shared.content and not carries_a_frame(text, layout_refs)
    assert not carries_a_frame(json.dumps(rt.ledger.receipts.read()))  # receipts list references, never a frame


def test_after_forget_no_image_bytes_of_the_forgotten_moments_remain_in_the_data_folder(tmp_path, monkeypatch):
    rt, c, frames, _ = published_box(tmp_path, monkeypatch)
    w = refund(rt)
    day = tw.at(-4, "00:00:00"), tw.at(-4, "23:59:59")
    refs = [r for r, m in rt.index.moments_by_refs(frame_layout.frame_refs(w)).items() if day[0] <= m.ts <= day[1]]
    assert refs
    rt.catalog.edit(w["id"], {"expected_revision": w["revision"], "frame_layout": {"order": refs, "hidden": []}})
    pixels = []
    for ref in refs:
        for r in (thumb(c, ref), c.get(f"/v1/frames/{ref}")):
            assert r.status_code == 200
            pixels.append(r.content)
    # what would identify these images on disk: each whole, a slice from its middle, its base64 form, and the drawing
    needles = {p for p in pixels} | {p[len(p) // 2: len(p) // 2 + 64] for p in pixels} | {base64.b64encode(p)[:64] for p in pixels}
    needles |= {b"Sample frame", b"<svg", b"image/svg+xml"}

    def residue() -> dict:
        found = {}
        for path in sorted(p for p in Path(rt.settings.home).rglob("*") if p.is_file()):
            data = path.read_bytes()
            hits = [n[:24] for n in needles if n in data]
            if hits:
                found[str(path.relative_to(rt.settings.home))] = hits
        return found

    assert residue() == {}  # memoryd never wrote a frame anywhere, not even while serving them
    rt.forget(*day)
    assert residue() == {}
    for ref in refs:
        assert thumb(c, ref).json()["code"] == "no_moment"
        assert rt.capture._http.get(f"/frames/{frame_id_of(ref)}").status_code == 404  # the stand-in's copy is gone too
    assert not set(refs) & frame_layout.layout_refs(rt.catalog.get(w["id"]))


def test_the_stand_in_draws_each_sample_screen_moment_and_escapes_its_text(tmp_path):
    fixture = tmp_path / "day.json"
    hostile = 'A <script>alert(1)</script> href="javascript:x" onload=y @import url(z) <foreignObject>'
    fixture.write_text(json.dumps({"moments": [
        {"type": "OCR", "time": "09:00:00", "app": "Code <b>", "window": 'win" onclick="x', "url": "https://e.com/a?b=c",
         "text_source": "ocr", "text": hostile},
        {"type": "Audio", "time": "09:01:00", "speaker": "Sam", "text": "hello"}]}), encoding="utf-8")
    app = build_fixture_app(KEY, fixture=fixture, now=NOW)
    cap = TestClient(app, base_url="http://capture", headers={"Authorization": f"Bearer {KEY}"})
    r = cap.get("/frames/1")
    assert r.status_code == 200 and safe_svg(r.content) and b"<script" not in r.content and b"Sample frame" in r.content
    assert cap.get("/frames/2").status_code == 404  # audio has no frame
    assert TestClient(app, base_url="http://capture").get("/frames/1").status_code == 403  # the key is required, as for search
    meta = cap.get("/frames/1/metadata").json()
    assert meta["frame_id"] == 1 and meta["timestamp"].endswith("Z")
