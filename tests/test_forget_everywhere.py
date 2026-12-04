"""Forget, with every store holding something taken from memory at once.

Each feature's own tests scan its own store. This one fills all of them the way the guided demo does (the sandbox's
recorded and sample runs, through the Control API), checks each store really holds markers that came from memory,
forgets everything, and then reads every file under the data folder byte by byte. A store added later that copies
memory and does not register with the store registry fails here.
"""

import json
import re
import time
from collections import Counter
from pathlib import Path

from starlette.testclient import TestClient

from memoryd.config import REPO_ROOT, Settings
from memoryd.fixture_capture import WEEK_FIXTURE
from memoryd.runtime import build_runtime
from memoryd.server import build_app

from .conftest import NOW, fixture_capture

CONSOLE = "mlc_everywhere"
# order ids, ticket numbers, amounts and versions: strings that reach a store only by being copied out of memory
MARKER = re.compile(r"[A-Z]{2,}-\d{3,}|#\d{4,}|\$\d[\d,]*\.\d{2}|v\d+\.\d+\.\d+")


def idle(rt, seconds: float = 60.0) -> None:
    """Wait until no routine, group or assistant turn is running (the sample runs are threads)."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if rt.routines.status()["running"] is None and not rt.agents.running():
            return
        time.sleep(0.05)
    raise AssertionError(f"still running after {seconds} s: {rt.routines.status()['running']}")


def ok(r):
    assert r.status_code == 200, f"{r.request.method} {r.request.url.path} -> {r.status_code} {r.text[:300]}"
    return r.json()


def hits(home: Path, markers: set[str]) -> dict[str, Counter]:
    out: dict[str, Counter] = {}
    needles = [(m, m.encode()) for m in markers]
    for p in sorted(home.rglob("*")):
        if not p.is_file():
            continue
        raw = p.read_bytes()
        found = Counter({m: raw.count(b) for m, b in needles if b in raw})
        if found:
            out[str(p.relative_to(home))] = found
    return out


def test_forget_of_everything_leaves_no_marker_from_memory_in_any_store(tmp_path, monkeypatch):
    monkeypatch.delenv("MEMORYLAYER_POLICY", raising=False)
    home = tmp_path / "home"
    s = Settings(home=home, host="127.0.0.1", port=7341, capture_url="http://capture", capture_key="k", notify=False, demo=True)
    rt = build_runtime(s, clock=lambda: NOW, capture=fixture_capture(now=NOW, extra=(WEEK_FIXTURE,)))
    c = TestClient(build_app(rt, CONSOLE), base_url="http://127.0.0.1:7341")
    c.headers["Authorization"] = f"Bearer {CONSOLE}"
    rt.ingest_now()

    # the workflow agents' recorded run, then the owner's review (nothing else may build on an unreviewed workflow)
    ok(c.post("/v1/demo/workflows/replay", json={"pace": 0}))
    idle(rt)
    refund = next(w for w in ok(c.get("/v1/workflows"))["workflows"] if "refund" in w["title"].lower())
    ok(c.post(f"/v1/workflows/{refund['id']}/edit", json={"expected_revision": refund["revision"], "review_status": "reviewed"}))

    # the skill learner's sample run
    ok(c.post("/v1/demo/skills/replay", json={"pace": 0}))
    idle(rt)

    # the automation finder's sample proposal, approved, and one sample test run
    ok(c.post("/v1/demo/automations/propose", json={"pace": 0}))
    idle(rt)
    proposal = ok(c.get("/v1/automations"))["proposals"][0]
    ok(c.post(f"/v1/automations/proposals/{proposal['id']}/preview", json={}))
    ok(c.post(f"/v1/automations/proposals/{proposal['id']}/approve", json={}))
    automation = ok(c.get("/v1/automations"))["automations"][0]
    ok(c.post(f"/v1/demo/automations/{automation['id']}/run", json={"pace": 0}))
    idle(rt)

    # the assistant, switched on as its panel does, and its sample turn
    disclosure = ok(c.get("/v1/assistant"))["disclosure"]["version"]
    ok(c.post("/v1/assistant/settings", json={"on": True, "disclosure": disclosure}))
    ok(c.post("/v1/demo/assistant/ask", json={}))
    idle(rt)

    # shared with the team, a teammate's version compared, and the project agent's status drafted and published
    source = {"kind": "workflow", "id": refund["id"]}
    confirm = ok(c.post("/v1/team/preview", json={"source": source}))["confirm"]
    ok(c.post("/v1/team/share", json={"source": source, "confirm": confirm}))
    theirs = next(i for i in ok(c.get(f"/v1/team/workflows/{refund['id']}/matches"))["items"] if not i.get("own"))
    ok(c.post("/v1/demo/team/suggest", json={"workflow_id": refund["id"], "item_id": theirs["id"]}))
    idle(rt)
    ok(c.post("/v1/demo/team/decision", json={}))
    ok(c.post("/v1/demo/team/draft", json={}))
    idle(rt)
    ok(c.post("/v1/demo/team/draft/publish", json={}))

    # markers that came from the owner's memory, leaving out what the sample teammates wrote themselves
    teammates = set(MARKER.findall((REPO_ROOT / "fixtures" / "team_sample.json").read_text(encoding="utf-8")))
    conn = rt.index.db.conn()
    markers = {m for row in conn.execute("SELECT text, coalesce(window, ''), coalesce(url, '') FROM moments")
               for m in MARKER.findall(" ".join(row))} - teammates
    assert len(markers) >= 10, markers

    before = hits(home, markers)
    holding = {f.split("/")[0] for f in before}
    # routines/ is where an approved automation keeps its results (the routines' own log holds no marker here; its
    # Forget is covered in test_routines.py)
    for store in ("workflows", "skills", "routines", "assistant", "team"):
        assert store in holding, f"{store} holds no marker before Forget, so this test would prove nothing about it: {sorted(holding)}"
    assert any(f.startswith("memory.sqlite") for f in before)

    result = ok(c.post("/v1/forget", json={"from": "2000-01-01T00:00:00Z", "to": "2100-01-01T00:00:00Z"}))
    assert not result.get("errors"), result
    idle(rt)

    left = hits(home, markers)
    assert left == {}, f"after Forget of everything these files still hold markers from memory: { {f: dict(v) for f, v in left.items()} }"
    assert conn.execute("SELECT count(*) FROM moments").fetchone()[0] == 0
    assert ok(c.get("/v1/receipts/verify"))["ok"] is True
