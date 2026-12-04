"""Start at login: the LaunchAgent files are valid and install/uninstall only touch our own files."""

import plistlib
import subprocess
import sys

import pytest

from memoryd import service


def test_launch_agents_are_valid_and_point_at_this_repo(tmp_path):
    lines = service.install(tmp_path / "home", ["memoryd", "capture"], agents_dir=tmp_path / "agents", load=False)
    assert len(lines) == 2
    files = sorted((tmp_path / "agents").glob("*.plist"))
    assert [f.name for f in files] == ["dev.memorylayer.capture.plist", "dev.memorylayer.memoryd.plist"]
    for f in files:
        spec = plistlib.loads(f.read_bytes())
        assert spec["RunAtLoad"] and spec["KeepAlive"]
        assert spec["EnvironmentVariables"]["MEMORYLAYER_HOME"] == str(tmp_path / "home")
        if sys.platform == "darwin":
            assert subprocess.run(["plutil", "-lint", str(f)], capture_output=True).returncode == 0
    m = plistlib.loads((tmp_path / "agents" / "dev.memorylayer.memoryd.plist").read_bytes())
    assert m["ProgramArguments"][-4:] == ["memoryd", "serve", "--log-level", "warning"]
    c = plistlib.loads((tmp_path / "agents" / "dev.memorylayer.capture.plist").read_bytes())
    assert c["ProgramArguments"][-1].endswith("capture/run.sh")
    assert service.uninstall(["memoryd", "capture"], agents_dir=tmp_path / "agents", unload=False) == [
        f"memoryd: removed {tmp_path / 'agents' / 'dev.memorylayer.memoryd.plist'}",
        f"capture: removed {tmp_path / 'agents' / 'dev.memorylayer.capture.plist'}"]
    assert list((tmp_path / "agents").glob("*")) == []


LOGS = """
import logging, sys
from memoryd.cli import configure_logging
configure_logging(sys.argv[1])
from mcp.server import MCPServer
MCPServer("probe")  # the MCP library configures logging at INFO when a server is built: a no-op once memoryd has
logging.getLogger("httpx").info('HTTP Request: GET http://127.0.0.1:3030/search "HTTP/1.1 200 OK"')
logging.getLogger("mcp.server.streamable_http_manager").info("StreamableHTTP session manager started")
logging.getLogger("uvicorn.error").info("Started server process")
logging.getLogger("memoryd").warning("the policy file p has an error: e")
"""


@pytest.mark.parametrize("level, lines", [("warning", 1), ("info", 4)])
def test_the_log_level_governs_every_logger_the_libraries_too(level, lines):
    """`memoryd serve --log-level warning` (as the LaunchAgent runs it): no per-request line from the HTTP client or the
    MCP library; memoryd's own warnings (a policy file that locks memoryd) stay."""
    out = subprocess.run([sys.executable, "-c", LOGS, level], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    got = out.stderr.splitlines()
    assert len(got) == lines, got
    assert "WARNING memoryd: the policy file p has an error" in got[-1]
