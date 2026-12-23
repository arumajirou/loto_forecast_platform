"""GPU lease for explicitly authorized, systemd-contained local worker."""
from __future__ import annotations

import fcntl
import json
import os
import subprocess
import time
import urllib.request
from contextlib import contextmanager
from pathlib import Path

from loto.optimization.nf_gpu_runtime import gpu_idle

GPU_LOCK = Path("/mnt/e/env/tools/nf-v13-gpu.lock")


def check_router() -> None:
    state = subprocess.run(["systemctl", "--user", "is-active", "llama-swap-hermes.service"],
                           capture_output=True, text=True, timeout=10)
    if state.stdout.strip() not in {"inactive", "failed"}:
        raise RuntimeError("LLM_ROUTER_NOT_STOPPED")
    with urllib.request.urlopen("http://127.0.0.1:18083/control/status", timeout=5) as response:
        status = json.load(response)
    if status.get("in_flight") != 0 or status.get("state") not in {"OPEN", "CLOSED"}:
        raise RuntimeError("LLM_GATE_BUSY_OR_UNKNOWN")


def check_foreign_gpu() -> None:
    own = Path("/proc/self/cgroup").read_text()
    pids = subprocess.check_output(["nvidia-smi", "--query-compute-apps=pid",
                                     "--format=csv,noheader,nounits"], text=True, timeout=10)
    for pid in pids.splitlines():
        pid = pid.strip()
        if not pid:
            continue
        if not pid.isdecimal():
            raise RuntimeError("GPU_PID_QUERY_INVALID")
        try:
            other = Path(f"/proc/{pid}/cgroup").read_text()
        except FileNotFoundError:
            continue  # process ended between the query and /proc read
        if other != own:
            raise RuntimeError("FOREIGN_GPU_COMPUTE_PROCESS")


def watchdog() -> None:
    check_router()
    check_foreign_gpu()


@contextmanager
def gpu_lease():
    if os.environ.get("LOTO_NF_GPU_ENABLE") != "1":
        raise RuntimeError("GPU_WORKER_NOT_AUTHORIZED")
    # Require service containment, not arbitrary terminal/API execution.
    if ".service" not in Path("/proc/self/cgroup").read_text():
        raise RuntimeError("GPU_WORKER_REQUIRES_SYSTEMD_SERVICE")
    with GPU_LOCK.open("a") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        check_router()
        gpu_idle()
        try:
            yield
        finally:
            for i in range(6):
                try:
                    gpu_idle()
                    break
                except RuntimeError:
                    if i == 5:
                        raise
                    time.sleep(2)
            check_router()
