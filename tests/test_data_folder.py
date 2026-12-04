"""The data folder is private, and `memoryd forget` in the terminal goes through the running memoryd.

Never let these tests reach a real capture service: the in-process Forget would delete from it. They point
MEMORYLAYER_CAPTURE_URL at a closed port.
"""

import os
import stat
from datetime import timedelta

import httpx
import pytest
from starlette.testclient import TestClient

from memoryd import cli
from memoryd.config import Settings
from memoryd.db import iso
from memoryd.index import MemoryIndex
from memoryd.runtime import build_runtime
from memoryd.server import build_app

from .conftest import NOW, fixture_capture
from .test_workflows import make_rt


@pytest.fixture
def loose_umask():
    """Run as a default shell would (umask 022), so the test proves memoryd sets its own."""
    old = os.umask(0o022)
    yield
    os.umask(old)


def exposed(home) -> list[str]:
    """Everything under home that another account could read, write or enter. The capture service's own folder is
    0700 and memoryd does not walk into it (its files are the capture service's), so only the folder itself counts."""
    out = []
    for p in [home, *home.rglob("*")]:
        rel = p.relative_to(home)
        if rel.parts[:1] == ("capture",) and len(rel.parts) > 1:
            continue
        mode = p.lstat().st_mode
        if stat.S_IMODE(mode) & 0o077:
            out.append(f"{rel} {oct(stat.S_IMODE(mode))}")
    return out


def test_an_old_install_is_made_private_and_stays_private(tmp_path, monkeypatch, loose_umask):
    monkeypatch.delenv("MEMORYLAYER_POLICY", raising=False)
    home = tmp_path / "home"
    for d in ("run", "logs", "workflows", "capture"):
        (home / d).mkdir(parents=True)
    idx = MemoryIndex(home / "memory.sqlite")  # an index with its WAL and shared-memory files, as a running memoryd leaves them
    idx.db.conn().execute("INSERT INTO meta(key, value) VALUES ('x', 'y')")
    for rel, text in (("run/console.token", "tok"), ("logs/memoryd.log", "started"), ("workflows/catalog.json", "{}"),
                      ("capture/frames.db", "the capture service's")):
        (home / rel).write_text(text)
    for p in [home, *home.rglob("*")]:
        p.chmod(0o755 if p.is_dir() else 0o644)
    assert {"memory.sqlite-wal 0o644", "memory.sqlite-shm 0o644", "run/console.token 0o644"} <= set(exposed(home))

    s = Settings(home=home, host="127.0.0.1", port=7341, capture_url="http://capture", capture_key="k", notify=False)
    rt = build_runtime(s, clock=lambda: NOW, capture=fixture_capture())
    assert exposed(home) == []
    assert stat.S_IMODE((home / "capture" / "frames.db").stat().st_mode) == 0o644  # not memoryd's file, behind a 0700 folder

    os.umask(0o022)  # whatever the process umask, files memoryd creates from here on are private too
    rt.ingest_now()
    rt.forget(NOW - timedelta(hours=1), NOW)
    rt.ledger.receipts.append({"ts": iso(NOW), "tool": "x", "client_id": "owner", "decision": "allow", "released": []})
    assert exposed(home) == []


# ---------------------------------------------------------------------------------------------- memoryd forget
@pytest.fixture
def terminal(tmp_path, monkeypatch):
    """A data folder and the environment `memoryd forget` reads, with no real capture service reachable."""
    monkeypatch.delenv("MEMORYLAYER_POLICY", raising=False)
    home = tmp_path / "home"
    monkeypatch.setenv("MEMORYLAYER_HOME", str(home))
    monkeypatch.setenv("MEMORYLAYER_PORT", "7411")
    monkeypatch.setenv("MEMORYLAYER_CAPTURE_URL", "http://127.0.0.1:9")  # closed: the in-process path must not reach a real one
    monkeypatch.setenv("MEMORYLAYER_SEARCH", "keyword")
    return home


def forget_args():
    return ["forget", "--from", iso(NOW - timedelta(days=1)), "--to", iso(NOW), "--yes"]


def test_forget_in_the_terminal_is_done_by_the_running_memoryd(terminal, monkeypatch, capsys):
    rt = make_rt(terminal)
    (terminal / "run").mkdir(exist_ok=True)
    (terminal / "run" / "console.token").write_text("console-tok")
    client = TestClient(build_app(rt, "console-tok"), base_url="http://127.0.0.1:7411")
    seen = []

    def post(url, json=None, headers=None, timeout=None):
        seen.append(url)
        return client.post(url.split(":7411", 1)[1], json=json, headers=headers)

    monkeypatch.setattr(httpx, "post", post)
    before = rt.index.stats()["moments"]
    assert cli.main(forget_args()) == 0
    out = capsys.readouterr().out
    assert seen == ["http://127.0.0.1:7411/v1/forget"] and "Done by the running memoryd at 127.0.0.1:7411" in out
    receipt = rt.ledger.receipts.read()[-1]
    assert receipt["tool"] == "forget" and rt.index.stats()["moments"] < before  # the daemon's own runtime did it


def test_forget_in_the_terminal_does_it_itself_when_no_memoryd_answers(terminal, monkeypatch, capsys):
    rt = make_rt(terminal)
    before = rt.index.stats()["moments"]

    def refused(*a, **kw):
        raise httpx.ConnectError("connection refused")

    monkeypatch.setattr(httpx, "post", refused)
    assert cli.main(forget_args()) == 0
    out = capsys.readouterr().out
    assert "No memoryd was running, so this command did it itself." in out
    assert MemoryIndex(terminal / "memory.sqlite").stats()["moments"] < before


def test_forget_in_the_terminal_never_races_a_memoryd_it_cannot_use(terminal, monkeypatch, capsys):
    rt = make_rt(terminal)
    before = rt.index.stats()["moments"]
    client = TestClient(build_app(rt, "the-sandbox-token"), base_url="http://127.0.0.1:7411")
    monkeypatch.setattr(httpx, "post", lambda url, json=None, headers=None, timeout=None:
                        client.post(url.split(":7411", 1)[1], json=json, headers=headers))
    assert cli.main(forget_args()) == 1
    err = capsys.readouterr().err
    assert "Nothing deleted" in err and "another data folder" in err
    assert rt.index.stats()["moments"] == before and not any(r["tool"] == "forget" for r in rt.ledger.receipts.read())
