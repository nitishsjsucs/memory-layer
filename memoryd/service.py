"""`memoryd service`: start memoryd and the capture service at login, as macOS LaunchAgents (per user, no admin).

Both restart if they crash. Logs go to ~/.memorylayer/logs. Uninstall removes the agents and stops the processes.
The capture service started this way is its own app in macOS's eyes, so the first time it runs, macOS asks again for
Screen Recording, Microphone and Accessibility, this time for `capture-service` instead of Terminal. Rebuilding it may
ask again.
"""

from __future__ import annotations

import os
import plistlib
import shutil
import subprocess
from pathlib import Path

from .config import REPO_ROOT

LABELS = {"memoryd": "dev.memorylayer.memoryd", "capture": "dev.memorylayer.capture"}
AGENTS_DIR = Path("~/Library/LaunchAgents").expanduser()


def plists(home: Path) -> dict[str, dict]:
    uv = shutil.which("uv") or "/opt/homebrew/bin/uv"
    logs = home / "logs"
    path = os.pathsep.join(dict.fromkeys([str(Path(uv).parent), "/opt/homebrew/bin", "/usr/local/bin", "/usr/bin", "/bin", "/usr/sbin", "/sbin"]))
    env = {"PATH": path, "MEMORYLAYER_HOME": str(home), "MEMORYLAYER_NOTIFY": "1"}
    return {
        "memoryd": {
            "Label": LABELS["memoryd"],
            "ProgramArguments": [uv, "run", "--quiet", "--project", str(REPO_ROOT), "memoryd", "serve", "--log-level", "warning"],
            "EnvironmentVariables": env,
            "WorkingDirectory": str(REPO_ROOT),
            "RunAtLoad": True,
            "KeepAlive": True,
            "ThrottleInterval": 10,
            "StandardOutPath": str(logs / "memoryd.log"),
            "StandardErrorPath": str(logs / "memoryd.log"),
        },
        "capture": {
            "Label": LABELS["capture"],
            "ProgramArguments": ["/bin/bash", str(REPO_ROOT / "capture" / "run.sh")],
            "EnvironmentVariables": env,
            "WorkingDirectory": str(REPO_ROOT),
            "RunAtLoad": True,
            "KeepAlive": True,
            "ThrottleInterval": 30,
            "ProcessType": "Interactive",
            "StandardOutPath": str(logs / "capture.log"),
            "StandardErrorPath": str(logs / "capture.log"),
        },
    }


def _launchctl(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["launchctl", *args], capture_output=True, text=True)


def install(home: Path, which: list[str], agents_dir: Path = AGENTS_DIR, load: bool = True) -> list[str]:
    out = []
    agents_dir.mkdir(parents=True, exist_ok=True)
    (home / "logs").mkdir(parents=True, exist_ok=True)
    domain = f"gui/{os.getuid()}"
    for name in which:
        spec = plists(home)[name]
        path = agents_dir / f"{spec['Label']}.plist"
        with path.open("wb") as f:
            plistlib.dump(spec, f)
        if load:
            _launchctl("bootout", domain, str(path))  # replace a previous version cleanly
            r = _launchctl("bootstrap", domain, str(path))
            if r.returncode != 0:
                raise RuntimeError(f"launchctl bootstrap {name}: {(r.stderr or r.stdout).strip()}")
        out.append(f"{name}: {path}{' (loaded, starts at login)' if load else ''}")
    return out


def uninstall(which: list[str], agents_dir: Path = AGENTS_DIR, unload: bool = True) -> list[str]:
    out = []
    domain = f"gui/{os.getuid()}"
    for name in which:
        path = agents_dir / f"{LABELS[name]}.plist"
        if unload:
            _launchctl("bootout", domain, str(path))
        if path.exists():
            path.unlink()
            out.append(f"{name}: removed {path}")
        else:
            out.append(f"{name}: not installed")
    return out


def status(which: list[str], agents_dir: Path = AGENTS_DIR) -> list[str]:
    out = []
    for name in which:
        path = agents_dir / f"{LABELS[name]}.plist"
        r = _launchctl("print", f"gui/{os.getuid()}/{LABELS[name]}")
        state = "not installed" if not path.exists() else ("running" if "state = running" in r.stdout else "installed, not running")
        out.append(f"{name}: {state}")
    return out
