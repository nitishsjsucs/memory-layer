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
