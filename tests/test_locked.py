"""The locked state: a policy file that is missing, unreadable or invalid, at start or while running.

Nothing is released (every agent call is refused with reason policy_invalid and a receipt), nothing new is stored (an
ingest pass fetches, purges and expires nothing, and no cursor moves), Memory Layer's own agents do not start, and the
owner keeps the console: no Control API route answers 500. The next valid read ends it, with no restart.
"""

from __future__ import annotations

import os
import re
import shutil
import threading
from datetime import timedelta
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from memoryd.config import REPO_ROOT, Settings
from memoryd.ingest import CONTENT_TYPES
from memoryd.policy import PolicyError, load_policy
from memoryd.routines import Outcome
from memoryd.runtime import build_runtime
from memoryd.server import build_app

from .conftest import NOW, fixture_capture
from .test_registry import rpc
from .test_routines import write_routine

CONSOLE = "mlc_locked_test"
SHIPPED = REPO_ROOT / "policy" / "policy.yaml"
EARLY = NOW - timedelta(hours=2, minutes=30)  # 14:00 local: the sample day's last four moments have not happened yet
LATE_APPS = {"Messages", "Figma", "Code", "Terminal"}  # what arrives between 14:00 and 16:30


def _unreadable(p: Path) -> None:
    p.chmod(0)


BREAKS = {
    "syntax error": lambda p: p.write_text(p.read_text() + "\nclients: [unclosed\n"),
    "unknown nested field": lambda p: p.write_text(p.read_text().replace("        max_items: 5\n", "        max_items: 5\n        colour: blue\n", 1)),
    "unknown top-level key": lambda p: p.write_text(p.read_text() + "\nretension_days: 7\n"),
    "file deleted": lambda p: p.unlink(),
    "file unreadable": _unreadable,
}
ERRORS = {"syntax error": "not valid YAML at line", "unknown nested field": "unknown field", "unknown top-level key": "retension_days",
          "file deleted": "does not exist", "file unreadable": "cannot be read"}


class Quick:
    """A routine driver that finishes at once (a scripted run; the real Claude Code is never started)."""

    name = "scripted"

    def __init__(self):
        self.runs = 0

    def available(self):
        return None

    def run(self, s):
        self.runs += 1
        return Outcome("finished", "done")


def make(home: Path, now, *, locked_ok: bool = True):
    s = Settings(home=home, host="127.0.0.1", port=7341, capture_url="http://capture", capture_key="k", notify=False)
    clock = {"now": now}
    rt = build_runtime(s, clock=lambda: clock["now"], capture=fixture_capture(now=NOW), locked_ok=locked_ok)
    return rt, clock


@pytest.fixture
def sandbox(tmp_path, monkeypatch):
    """A data folder with its own policy file (which wins over the shipped one), one owner routine, a connected agent,
    and the sample day ingested up to 14:00."""
    monkeypatch.delenv("MEMORYLAYER_POLICY", raising=False)
    home = tmp_path / "home"
    home.mkdir()
    shutil.copy(SHIPPED, home / "policy.yaml")
    write_routine(home / "routines", "hourly-check", client="workflow_hourly")
    rt, clock = make(home, EARLY)
    driver = Quick()
    rt.routines.driver_factory = lambda: driver
    token = rt.clients.mint("cursor", "Cursor")
    first = rt.ingest_now()
    assert first["added"] and "stopped" not in first
    c = TestClient(build_app(rt, CONSOLE), base_url="http://127.0.0.1:7341", headers={"Authorization": f"Bearer {CONSOLE}"})
    yield {"rt": rt, "clock": clock, "home": home, "path": home / "policy.yaml", "token": token, "c": c, "driver": driver}
    (home / "policy.yaml").chmod(0o600) if (home / "policy.yaml").exists() else None


def cursors(rt) -> dict:
    return {ct: rt.index.cursor(ct) for ct in CONTENT_TYPES}


def policy_events(q) -> list:
    out = []
    while not q.empty():
        e = q.get_nowait()
        if e["kind"] == "policy":
            assert set(e) == {"seq", "kind", "at", "valid"}  # a signal, never the error text or the file's content
            out.append(e["valid"])
    return out


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads a file whatever its mode")
@pytest.mark.parametrize("how", list(BREAKS))
def test_a_policy_file_broken_while_running_locks_memoryd_until_it_is_fixed(sandbox, how):
    rt, c, clock, path = sandbox["rt"], sandbox["c"], sandbox["clock"], sandbox["path"]
    good = load_policy(path)
    text = path.read_text()
    q = rt.events.subscribe()
    before_moments, before_cursors = rt.index.stats()["moments"], cursors(rt)
    assert before_moments and all(m.app not in {"Messages", "Figma"} for m in rt.index.moments_in(None, NOW - timedelta(days=1), NOW))

    BREAKS[how](path)
    clock["now"] = NOW  # time passes while locked: the last four moments of the day happen now

    # status always answers, and says why
    st = c.get("/v1/status")
    assert st.status_code == 200
    pol = st.json()["policy"]
    assert pol["valid"] is False and ERRORS[how] in pol["error"] and pol["path"] == str(path)
    assert pol["version"] == good.version and pol["sha256"] == good.sha256[:12] and pol["since"]
    assert "Quixot" not in pol["error"] and "webhook" not in pol["error"].lower()  # names keys, never memory content

    # an agent's call is refused with a receipt, over MCP and through the gate; the chain still verifies
    n = rt.ledger.receipts.count()
    out = rt.gate.search_memory(sandbox["token"], "coding_help", "webhook signature")
    assert (out["decision"], out["reason"], out["items"]) == ("deny", "policy_invalid", []) and "policy file" in out["message"]
    rec = rt.ledger.receipts.get(out["receipt_id"])
    assert (rec["decision"], rec["reason"], rec["purpose"], rec["released"]) == ("deny", "policy_invalid", "coding_help", [])
    assert (rec["policy_version"], rec["policy_sha256"]) == (good.version, good.sha256[:12])  # the last valid policy
    with c:
        res = rpc(c, sandbox["token"], "tools/call", {"name": "recent_activity", "arguments": {"purpose": "coding_help"}})
    assert not res.get("isError") and '"policy_invalid"' in res["content"][0]["text"]
    own = rt.clients.mint("workflow_discover", "Discover")  # Memory Layer's own agents are refused the same way
    ws = rt.gate.workflow_workspace(own, "context")
    assert ws["ok"] is False and "policy file" in ws["error"]
    assert rt.ledger.receipts.count() == n + 3 and rt.ledger.receipts.verify().ok
    lens = c.post("/v1/lens", json={"agent": "cursor", "purpose": "coding_help", "q": "webhook"})
    assert lens.status_code == 200 and lens.json()["reason"] == "policy_invalid"  # the owner's preview shows the refusal

    # ingest stores nothing and no cursor moves; the pass says it stopped and why
    rep = c.post("/v1/ingest").json()
    assert rep["stopped"] == "policy_invalid" and ERRORS[how] in rep["why"] and rep["added"] == rep["fetched"] == 0
    assert rt.index.stats()["moments"] == before_moments and cursors(rt) == before_cursors

    # Memory Layer's own agents do not start, by hand or on schedule
    rt.routines.configure("hourly-check", on=True)  # the owner may still switch it on; it just does not run
    r = c.post("/v1/routines/hourly-check/start")
    assert r.status_code == 423 and r.json()["code"] == "policy_invalid"
    assert c.post("/v1/workflows/agents/run").json()["code"] == "policy_invalid"
    assert rt.routines.tick() is None and sandbox["driver"].runs == 0

    # the owner keeps the console: no route answers 500
    walk_routes(c, rt)

    # fixed: no restart. The fixed file also excludes an app that was stored and one that arrived meanwhile.
    if not path.exists():
        path.write_text(text)
    path.chmod(0o600)
    path.write_text(text.replace("    apps: [1Password,", "    apps: [Notion, Figma, 1Password,", 1))
    assert c.get("/v1/status").json()["policy"] == {**pol, "valid": True, "error": None, "since": None,
                                                    "version": good.version, "sha256": load_policy(path).sha256[:12]}
    assert rt.gate.search_memory(sandbox["token"], "coding_help", "webhook signature")["decision"] == "allow"
    rep = rt.ingest_now()
    assert "stopped" not in rep and rep["added"] >= 3 and rep["purged"] == 1  # caught up; Notion purged by the new rule
    apps = {m.app for m in rt.index.moments_in(None, NOW - timedelta(days=1), NOW)}
    assert {"Messages", "Terminal"} <= apps and not {"Notion", "Figma"} & apps
    assert all(cursors(rt)[ct] >= (before_cursors[ct] or EARLY) for ct in CONTENT_TYPES if before_cursors[ct])
    rt.routines.start("hourly-check")
    rt.routines.wait("hourly-check", 5)
    assert sandbox["driver"].runs == 1
    assert policy_events(q) == [False, True]  # once per change, however many calls saw it


def walk_routes(c, rt) -> None:
    """Every GET route of the Control API, and the owner's main actions, while locked: none answers 500."""
    from starlette.routing import Route

    held = rt.index.moments_in(None, NOW - timedelta(days=1), NOW)
    ref = held[0].ref if held else "m-x"
    params = {"cid": "cursor", "rid": "hourly-check", "wid": "wf-missing", "seq": "1", "sid": "x", "aid": "auto-x", "pid": "p-x",
              "ref": ref, "did": "d-x", "iid": "i-x", "mid": "m-x", "tid": "t-x", "chat": "c-x", "cid2": "x"}
    seen = 0
    for route in c.app.routes:
        if not isinstance(route, Route) or "GET" not in (route.methods or ()) or route.path in ("/v1/events", "/mcp"):
            continue
        path = route.path
        for k, v in params.items():
            path = path.replace("{" + k + "}", v).replace("{" + k + ":int}", v).replace("{" + k + ":path}", v)
        path = re.sub(r"\{[a-z_]+(:[a-z]+)?\}", "x", path)  # any other id: not found is an answer too
        r = c.get(path)
        assert r.status_code != 500, (path, r.status_code, r.text[:300])  # 502/503: the capture service's own answer
        seen += 1
    assert seen > 40
    for method, path, body in [("POST", "/v1/pause", {"minutes": 5}), ("POST", "/v1/resume", {}),
                               ("GET", "/v1/forget/preview?last_minutes=5", None), ("POST", "/v1/forget", {"last_minutes": 1}),
                               ("GET", "/v1/receipts", None), ("GET", "/v1/receipts/verify", None), ("GET", "/v1/search?q=webhook", None),
                               ("GET", "/v1/agents", None), ("GET", "/v1/consent?status=all", None), ("GET", "/v1/policy", None),
                               ("GET", "/v1/home", None), ("GET", f"/v1/frames/{ref}/thumbnail", None),
                               ("POST", "/v1/routines/hourly-check/switch", {"on": False}), ("POST", "/v1/assistant/ask", {"question": "hi"})]:
        r = c.request(method, path, json=body)
        assert r.status_code != 500, (path, r.status_code, r.text[:300])
        if r.status_code >= 400:
            assert r.json().get("error"), path  # a refusal says why
    assert c.get("/v1/policy").json()["valid"] is False
    if held:
        assert c.get("/v1/search?q=webhook").json()["total"] >= 1  # the owner's own search
        assert c.get("/v1/agents").json()["agents"]


def walk_every_action(c) -> None:
    """Every other route of the Control API with an empty body, while locked: a refusal or an answer, never a 500."""
    from starlette.routing import Route

    for route in c.app.routes:
        if not isinstance(route, Route) or route.path in ("/v1/events", "/mcp"):
            continue
        for method in sorted((route.methods or set()) - {"GET", "HEAD"}):
            path = re.sub(r"\{[a-z_]+(:int)\}", "1", route.path)
            path = re.sub(r"\{[a-z_]+(:[a-z]+)?\}", "x", path)
            r = c.request(method, path, json={} if method == "POST" else None)
            assert r.status_code != 500, (method, path, r.status_code, r.text[:300])
            if r.status_code == 423:
                assert r.json()["code"] == "policy_invalid" and r.json()["error"]


class Holds:
    """A routine driver that runs until it is told to stop."""

    name = "scripted"

    def __init__(self):
        self.started, self.token = threading.Event(), None

    def available(self):
        return None

    def run(self, s):
        self.token = s.token
        self.started.set()
        while not s.stop.wait(0.01):
            pass
        return Outcome("stopped", "")


def test_a_run_in_progress_is_stopped_when_the_file_breaks(sandbox):
    rt, c, path = sandbox["rt"], sandbox["c"], sandbox["path"]
    holds = Holds()
    rt.routines.driver_factory = lambda: holds
    assert c.post("/v1/routines/hourly-check/start").status_code == 200 and holds.started.wait(5)
    assert rt.clients.authenticate(holds.token) == "workflow_hourly"
    BREAKS["syntax error"](path)
    assert rt.policy.refresh() is True  # what the watcher does every two seconds
    view = rt.routines.wait("hourly-check", 10)
    assert view["state"] == "idle" and view["last_run"]["state"] == "stopped"
    assert rt.clients.authenticate(holds.token) is None and rt.routines.running() == []  # its token died with it


def test_the_owner_can_revoke_and_end_access_while_locked(sandbox):
    rt, c, path = sandbox["rt"], sandbox["c"], sandbox["path"]
    claude = rt.clients.mint("claude_desktop", "Claude Desktop")
    pending = rt.gate.search_memory(claude, "coding_help", "webhook")
    assert pending["decision"] == "consent_pending"
    BREAKS["syntax error"](path)
    approved = c.post(f"/v1/consent/{pending['consent_id']}/approve", json={"duration": "1h"})
    assert approved.status_code == 200 and approved.json()["status"] == "approved"
    assert rt.gate.search_memory(claude, "coding_help", "webhook")["reason"] == "policy_invalid"  # an approval releases nothing either
    assert c.post(f"/v1/consent/{pending['consent_id']}/revoke").json()["status"] == "revoked"
    assert c.delete("/v1/agents/cursor").json() == {"revoked": True}


def test_starting_locked_and_recovering_without_a_restart(tmp_path, monkeypatch):
    monkeypatch.delenv("MEMORYLAYER_POLICY", raising=False)
    home = tmp_path / "home"
    home.mkdir()
    path = home / "policy.yaml"
    path.write_text(SHIPPED.read_text() + "\nretension_days: 7\n")
    with pytest.raises(PolicyError, match="retension_days"):  # one-shot commands that need the policy fail clearly
        make(home, NOW, locked_ok=False)
    rt, clock = make(home, NOW)
    q = rt.events.subscribe()
    st = rt.policy_state()
    assert st["valid"] is False and st["version"] is None and st["sha256"] is None and "retension_days" in st["error"]
    c = TestClient(build_app(rt, CONSOLE), base_url="http://127.0.0.1:7341", headers={"Authorization": f"Bearer {CONSOLE}"})
    assert c.get("/v1/status").json()["policy"]["valid"] is False
    assert c.get("/v1/policy").json()["purposes"] == []
    walk_routes(c, rt)  # with no valid file seen yet: the owner's views answer, describing no grants
    walk_every_action(c)
    assert c.post("/v1/resume").status_code == 200 and not rt.ledger.pause.is_paused(rt.clock())
    token = rt.clients.mint("cursor", "Cursor")
    out = rt.gate.search_memory(token, "coding_help", "webhook")
    rec = rt.ledger.receipts.get(out["receipt_id"])
    assert out["reason"] == "policy_invalid" and rec["policy_version"] is None and rec["policy_sha256"] is None  # none, honestly
    assert rt.ingest_now()["stopped"] == "policy_invalid" and rt.index.stats()["moments"] == 0
    assert "workflow-discover" in rt.routines.declared and not rt.routines.refused  # their purposes are checked once valid
    path.write_text(SHIPPED.read_text())
    assert rt.policy_state()["valid"] is True and policy_events(q) == [True]
    assert rt.ingest_now()["added"] > 10
    assert rt.gate.search_memory(token, "coding_help", "webhook signature")["decision"] == "allow"
    assert not rt.routines.refused


def test_the_serve_command_starts_locked_and_says_why_on_stderr(tmp_path, monkeypatch, capsys):
    """`memoryd serve` with an invalid file: memoryd starts locked (the server itself is not started here)."""
    import memoryd.cli as cli

    home = tmp_path / "home"
    home.mkdir()
    (home / "policy.yaml").write_text("version: 2\nclients: [\n")
    monkeypatch.setenv("MEMORYLAYER_HOME", str(home))
    monkeypatch.setenv("MEMORYLAYER_NOTIFY", "0")
    monkeypatch.setenv("MEMORYLAYER_INGEST_INTERVAL", "0")
    monkeypatch.delenv("MEMORYLAYER_POLICY", raising=False)
    started = {}

    def fake_run(app, **kw):
        started["kw"] = kw

    monkeypatch.setattr("uvicorn.run", fake_run)
    assert cli.main(["serve", "--log-level", "warning"]) == 0
    err = capsys.readouterr().err
    assert "started LOCKED" in err and "not valid YAML at line" in err and started["kw"]["log_level"] == "warning"
    assert cli.main(["ingest"]) == 2 and "policy file has an error" in capsys.readouterr().err  # needs the policy: fails clearly


def test_the_policy_source_announces_each_change_once_across_threads(tmp_path):
    from memoryd.runtime import PolicySource

    path = tmp_path / "policy.yaml"
    shutil.copy(SHIPPED, path)
    seen = []
    src = PolicySource(path, on_change=lambda st: seen.append(st["valid"]))
    src.refresh()
    seen.clear()
    path.write_text(path.read_text() + "\nbogus: 1\n")
    barrier = threading.Barrier(8)

    def hammer():
        barrier.wait()
        for _ in range(50):
            try:
                src()
            except PolicyError:
                pass

    threads = [threading.Thread(target=hammer) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert seen == [False] and src.locked
    shutil.copy(SHIPPED, path)
    assert src().version == load_policy(SHIPPED).version and seen == [False, True]


def test_unknown_top_level_keys_are_errors_and_every_shipped_policy_loads(tmp_path):
    f = tmp_path / "policy.yaml"
    f.write_text("version: 2\ningest: {}\nclinets: {}\n")
    with pytest.raises(PolicyError, match="unknown top-level key"):
        load_policy(f)
    f.write_text("purposes: {p: {}}\nclients: {a: {grant: {p: {sources: [screen]}}}}\n")
    with pytest.raises(PolicyError, match="unknown field"):
        load_policy(f)
    for p in [SHIPPED, *REPO_ROOT.glob("fixtures/**/*.yaml"), *REPO_ROOT.glob("tests/**/*.yaml")]:
        if "policy" in p.read_text(errors="replace")[:2000].lower() or p == SHIPPED:
            load_policy(p)
