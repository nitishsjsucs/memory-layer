"""CPU and memory sampler for memoryd and the capture service (the report's overhead budget needs both).

The capture process is found by the port it listens on (lsof), so no process name is assumed.
`cpu_pct` is percent of one core (can exceed 100); `cpu_pct_machine` divides by the number of cores.
"""

from __future__ import annotations

import os
import statistics
import subprocess
import threading
import time
from collections import deque
from typing import Callable
from urllib.parse import urlparse

import psutil


def pid_listening_on(port: int) -> int | None:
    try:
        out = subprocess.run(["lsof", "-nP", f"-iTCP:{port}", "-sTCP:LISTEN", "-t"], capture_output=True, text=True, timeout=3).stdout
    except (OSError, subprocess.TimeoutExpired):
        return None
    pids = [int(x) for x in out.split() if x.isdigit()]
    return pids[0] if pids else None


def port_of(url: str) -> int:
    u = urlparse(url)
    return u.port or (443 if u.scheme == "https" else 80)


class Sampler:
    def __init__(self, targets: dict[str, Callable[[], int | None]], keep: int = 120):
        self.targets = targets
        self.history: dict[str, deque] = {name: deque(maxlen=keep) for name in targets}
        self._procs: dict[str, psutil.Process] = {}
        self._lock = threading.Lock()
        self.cores = psutil.cpu_count() or 1

    @classmethod
    def for_settings(cls, capture_url: str) -> "Sampler":
        cap_port = port_of(capture_url)
        cache: dict = {}

        def capture_pid():
            # Re-resolve every 30 s in case the capture service restarts.
            if time.time() - cache.get("t", 0) > 30:
                cache["pid"], cache["t"] = pid_listening_on(cap_port), time.time()
            return cache["pid"]

        return cls({"memoryd": os.getpid, "capture": capture_pid})

    def _proc(self, name: str) -> psutil.Process | None:
        pid = self.targets[name]()
        if pid is None:
            self._procs.pop(name, None)
            return None
        p = self._procs.get(name)
        if p is None or p.pid != pid:
            try:
                p = psutil.Process(pid)
                p.cpu_percent(None)  # the first reading is always 0; prime it
            except psutil.Error:
                return None
            self._procs[name] = p
        return p

    def sample(self) -> dict:
        out = {}
        with self._lock:
            for name in self.targets:
                p = self._proc(name)
                if p is None:
                    out[name] = None
                    continue
                try:
                    with p.oneshot():
                        cpu = p.cpu_percent(None)
                        rss = p.memory_info().rss / 2**20
                except psutil.Error:
                    self._procs.pop(name, None)
                    out[name] = None
                    continue
                s = {"cpu_pct": round(cpu, 1), "cpu_pct_machine": round(cpu / self.cores, 2), "rss_mb": round(rss, 1)}
                self.history[name].append(s)
                out[name] = s
        return out

    def latest(self) -> dict:
        with self._lock:
            return {n: (h[-1] if h else None) for n, h in self.history.items()}

    def summary(self) -> dict:
        res = {}
        with self._lock:
            for name, h in self.history.items():
                if not h:
                    res[name] = None
                    continue
                cpus = sorted(x["cpu_pct"] for x in h)
                res[name] = {
                    "samples": len(h),
                    "cpu_pct_mean": round(statistics.fmean(cpus), 1),
                    "cpu_pct_p95": cpus[min(len(cpus) - 1, int(0.95 * len(cpus)))],
                    "cpu_pct_machine_mean": round(statistics.fmean(cpus) / self.cores, 2),
                    "rss_mb_max": max(x["rss_mb"] for x in h),
                }
        return res

    def run(self, interval: float, stop: threading.Event) -> None:
        while not stop.wait(interval):
            self.sample()
