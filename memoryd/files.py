"""File plumbing for everything memoryd keeps outside SQLite: private modes and crash-safe writes.

Every store under the data folder holds something personal (memory excerpts, the owner's notes, tokens), so:
  - folders are 0700 and files 0600, whatever the process umask is;
  - a write either fully replaces the old file or leaves it untouched (temp file, fsync, rename, fsync the folder).
"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

DIR_MODE = 0o700
FILE_MODE = 0o600


def private_umask() -> None:
    """Call once at process start: nothing memoryd creates is readable by other accounts."""
    os.umask(0o077)


def secure_dir(path: Path | str) -> Path:
    """Create the folder if needed and make it private. Safe to call on every start (it also fixes old installs)."""
    p = Path(path)
    p.mkdir(parents=True, exist_ok=True)
    try:
        p.chmod(DIR_MODE)
    except OSError:
        pass
    return p


def secure_file(path: Path | str) -> None:
    """Make an existing file private; a missing file is fine."""
    try:
        Path(path).chmod(FILE_MODE)
    except OSError:
        pass


def secure_tree(root: Path | str, skip: tuple[str, ...] = ()) -> int:
    """Make a folder tree private (fixes installs made before modes were enforced): folders 0700, files lose every
    group and other bit (the owner's own bits, such as execute, stay). Symlinks are not followed. A folder named in
    `skip` (relative to root) is made 0700 but not entered. Returns how many modes were changed."""
    root = secure_dir(root)
    changed = 0
    for dirpath, dirnames, filenames in os.walk(root):
        here = Path(dirpath)
        for name in list(dirnames):
            p = here / name
            if p.is_symlink():
                dirnames.remove(name)
                continue
            changed += _chmod_if(p, lambda m: DIR_MODE)
            if p.relative_to(root).as_posix() in skip:
                dirnames.remove(name)
        for name in filenames:
            p = here / name
            if not p.is_symlink():
                changed += _chmod_if(p, lambda m: m & 0o700)
    return changed


def _chmod_if(p: Path, want) -> int:
    try:
        mode = p.lstat().st_mode & 0o777
        if want(mode) != mode:
            p.chmod(want(mode))
            return 1
    except OSError:  # not ours, or gone: nothing to fix
        pass
    return 0


def write_atomic(path: Path | str, data: str | bytes, mode: int = FILE_MODE) -> None:
    """Replace `path` with `data` so a crash or power loss leaves either the old file or the new one, never a torn one."""
    p = Path(path)
    secure_dir(p.parent)
    raw = data.encode("utf-8") if isinstance(data, str) else data
    fd, tmp = tempfile.mkstemp(prefix=f".{p.name}.", suffix=".tmp", dir=p.parent)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, mode)
        os.replace(tmp, p)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    try:  # make the rename itself durable
        dfd = os.open(p.parent, os.O_RDONLY)
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)
    except OSError:
        pass


def write_json(path: Path | str, value, mode: int = FILE_MODE) -> None:
    write_atomic(path, json.dumps(value, indent=1, ensure_ascii=False), mode)


def read_json(path: Path | str, default=None, backup: Path | str | None = None):
    """Read a JSON store; a missing file gives `default`, and an unreadable one falls back to `backup` when given."""
    for candidate in (path, backup):
        if candidate is None:
            continue
        p = Path(candidate)
        if not p.exists():
            continue
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except (ValueError, OSError):
            continue
    return default
