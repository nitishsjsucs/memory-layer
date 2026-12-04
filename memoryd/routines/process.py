"""One child process that can always be ended, with everything it started.

The runner launches Claude Code, which may start processes of its own. So the child gets its own process group
(a new session), and ending it means ending the group: SIGTERM to every member, then SIGKILL to whatever ignored it,
and waiting until the kernel reports the group gone. Nothing is ever left running: a stop, a timeout, a normal exit
that left a straggler, an exception in the caller, memoryd's shutdown (`end_all`) and interpreter exit (atexit) all
end the group the same way.

Both pipes are always read. stdout is delivered line by line through a bounded queue (flow control, not loss);
stderr is drained into a small tail kept for the error message, so a child that floods it can never block on a full
pipe. A process that escapes its group (a grandchild calling setsid itself) is out of reach of this; Claude Code
reaching memoryd over HTTP starts no such process.
"""

from __future__ import annotations

import atexit
import os
import queue
import signal
import subprocess
import threading
import time
from pathlib import Path

GRACE_S = 3.0  # between SIGTERM and SIGKILL; short, so memoryd's own shutdown stays within a supervisor's patience
TAIL_BYTES = 16384
MAX_LINE = 8 << 20  # a longer stdout line arrives in pieces (each fails to parse and is skipped)
QUIET_AFTER_EXIT_S = 0.3  # stdout held open by a leftover child: once the process itself has exited, stop waiting
EOF = object()

_LIVE: set["Process"] = set()
_LIVE_LOCK = threading.Lock()


class Process:
    def __init__(self, cmd: list[str], *, cwd: Path | str, env: dict | None = None, grace_s: float = GRACE_S,
                 stdin: Path | None = None):
        """`stdin`: a file the child reads as its standard input (content never goes on a command line, where any
        process on the machine can read it); without it the child's stdin is empty."""
        self.grace_s = grace_s
        self.lines: queue.Queue = queue.Queue(maxsize=1000)
        self._tail = bytearray()
        self._tail_lock = threading.Lock()
        self._closed = threading.Event()
        self._quiet_since: float | None = None
        src = open(stdin, "rb") if stdin is not None else subprocess.DEVNULL
        try:
            self.proc = subprocess.Popen(cmd, cwd=cwd, env=env, stdin=src, stdout=subprocess.PIPE,
                                         stderr=subprocess.PIPE, start_new_session=True)
        finally:
            if stdin is not None:
                src.close()  # the child holds its own copy
        self.pgid = self.proc.pid  # a new session leader's group id is its pid
        with _LIVE_LOCK:
            _LIVE.add(self)
        self._readers = [threading.Thread(target=self._read_stdout, name="routine-stdout", daemon=True),
                         threading.Thread(target=self._drain_stderr, name="routine-stderr", daemon=True)]
        for t in self._readers:
            t.start()

    # ---------------------------------------------------------------- the pipes
    def _read_stdout(self) -> None:
        try:
            for raw in iter(lambda: self.proc.stdout.readline(MAX_LINE), b""):
                if not self._put(raw.decode("utf-8", "replace")):
                    return
        except (OSError, ValueError):
            pass
        self._put(EOF)

    def _put(self, item) -> bool:
        while not self._closed.is_set():
            try:
                self.lines.put(item, timeout=0.2)
                return True
            except queue.Full:
                continue
        return False

    def _drain_stderr(self) -> None:
        try:
            while chunk := self.proc.stderr.read1(65536):
                with self._tail_lock:
                    self._tail += chunk
                    del self._tail[:-TAIL_BYTES]
        except (OSError, ValueError):
            pass

    def next_line(self, timeout: float):
        """The next stdout line, EOF once stdout is closed, or None if nothing arrived within `timeout`. A child the
        process left behind keeps stdout open after the process exits, so an exited process that has said nothing
        for a moment counts as EOF too (the group is then ended, the child with it)."""
        try:
            line = self.lines.get(timeout=max(0.0, timeout))
            self._quiet_since = None
            return line
        except queue.Empty:
            if not self.exited():
                return None
            self._quiet_since = self._quiet_since or time.monotonic()
            return EOF if time.monotonic() - self._quiet_since >= QUIET_AFTER_EXIT_S else None

    def stderr_tail(self, chars: int = 800) -> str:
        with self._tail_lock:
            return bytes(self._tail).decode("utf-8", "replace")[-chars:]

    # ---------------------------------------------------------------- the group
    def exited(self) -> bool:
        return self.proc.poll() is not None

    @property
    def returncode(self) -> int | None:
        return self.proc.returncode

    def group_alive(self) -> bool:
        self.proc.poll()  # reap the leader if it exited, so a zombie leader does not count as a member
        try:
            os.killpg(self.pgid, 0)
        except ProcessLookupError:
            return False
        except PermissionError:  # macOS: only zombies are left in the group (nothing that can still run)
            return False
        return True

    def _signal(self, sig: int) -> None:
        try:
            os.killpg(self.pgid, sig)
        except (ProcessLookupError, PermissionError):
            pass

    def _wait_gone(self, seconds: float) -> bool:
        deadline = time.monotonic() + seconds
        while True:
            if not self.group_alive():
                return True
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.02)

    def end(self, grace_s: float | None = None) -> bool:
        """End the whole group: SIGTERM, then SIGKILL after the grace period; returns once the group is gone (True),
        or False if the kernel still reports a member 5 s after SIGKILL (never seen; reported, not hidden). Safe to call
        more than once, and after a normal exit (it then ends only stragglers)."""
        grace = self.grace_s if grace_s is None else grace_s
        gone = True
        if self.group_alive():
            self._signal(signal.SIGTERM)
            if not self._wait_gone(grace):
                self._signal(signal.SIGKILL)
                gone = self._wait_gone(5.0)
        try:
            self.proc.wait(timeout=1.0)
        except subprocess.TimeoutExpired:
            gone = False
        self._closed.set()
        for t, f in zip(self._readers, (self.proc.stdout, self.proc.stderr)):
            t.join(0.5)
            if t.is_alive():  # a process outside the group still holds the pipe: closing it now would block on the reader
                continue
            try:
                f.close()
            except (OSError, ValueError):
                pass
        with _LIVE_LOCK:
            _LIVE.discard(self)
        return gone


def live() -> list[Process]:
    with _LIVE_LOCK:
        return list(_LIVE)


def end_all(grace_s: float = GRACE_S) -> bool:
    """End every process the runner started that is still running (memoryd's shutdown, and interpreter exit)."""
    ok = True
    for p in live():
        ok = p.end(grace_s) and ok
    return ok


atexit.register(end_all, 1.0)
