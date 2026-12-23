"""Bounded subprocess execution with process-group cleanup.

All benchmark child processes run with argv arrays (never shell=True), inside a
new session so the whole process group can be signalled on timeout, and are
verified to be gone before the runner continues.
"""

from __future__ import annotations

import os
import signal
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class ProcessResult:
    argv: list[str]
    returncode: int | None
    stdout: str
    stderr: str
    timed_out: bool
    elapsed_seconds: float
    orphan_detected: bool


def _process_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _terminate_group(pid: int, grace_seconds: float = 2.0) -> bool:
    try:
        os.killpg(pid, signal.SIGTERM)
    except (ProcessLookupError, PermissionError):
        return not _process_alive(pid)
    deadline = time.monotonic() + grace_seconds
    while time.monotonic() < deadline:
        if not _process_alive(pid):
            return True
        time.sleep(0.05)
    try:
        os.killpg(pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        return not _process_alive(pid)
    deadline = time.monotonic() + grace_seconds
    while time.monotonic() < deadline:
        if not _process_alive(pid):
            return True
        time.sleep(0.05)
    return not _process_alive(pid)


def run_bounded(
    argv: list[str],
    *,
    timeout_seconds: float,
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
    stdin_data: str = "",
) -> ProcessResult:
    if not argv:
        raise ValueError("argv must not be empty")
    start = time.monotonic()
    process = subprocess.Popen(
        argv,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        start_new_session=True,
        cwd=str(cwd) if cwd is not None else None,
        env=env,
    )
    timed_out = False
    try:
        stdout_bytes, stderr_bytes = process.communicate(
            input=stdin_data.encode("utf-8"), timeout=timeout_seconds
        )
    except subprocess.TimeoutExpired:
        timed_out = True
        _terminate_group(process.pid)
        try:
            stdout_bytes, stderr_bytes = process.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            stdout_bytes, stderr_bytes = b"", b""
    elapsed = time.monotonic() - start
    orphan = _process_alive(process.pid) if timed_out else False
    if orphan:
        _terminate_group(process.pid)
        orphan = _process_alive(process.pid)
    return ProcessResult(
        argv=list(argv),
        returncode=process.returncode,
        stdout=stdout_bytes.decode("utf-8", errors="replace"),
        stderr=stderr_bytes.decode("utf-8", errors="replace"),
        timed_out=timed_out,
        elapsed_seconds=elapsed,
        orphan_detected=orphan,
    )
