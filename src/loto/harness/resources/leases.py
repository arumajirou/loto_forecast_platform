from __future__ import annotations

import asyncio
import fcntl
import json
import math
import os
import stat
import time
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import IO


class ResourceLeaseTimeout(TimeoutError):
    pass


class GpuHandoffBlocked(RuntimeError):
    """An unverified GPU handoff requires operator reconciliation."""


class FileResourceLeaseManager:
    """Cross-process advisory leases for model loading and exclusive writers on Linux."""

    def __init__(self, root: str | Path) -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)

    @staticmethod
    def _safe_name(resource: str) -> str:
        normalized = "".join(char if char.isalnum() or char in "-_." else "_" for char in resource)
        if not normalized or normalized in {".", ".."}:
            raise ValueError("invalid resource name")
        return normalized[:200]

    @staticmethod
    def _validate_wait(timeout_seconds: float, poll_seconds: float) -> None:
        if not all(math.isfinite(v) and v > 0 for v in (timeout_seconds, poll_seconds)):
            raise ValueError("lease timeout and poll interval must be finite and positive")

    @contextmanager
    def _open_lock(self, path: Path) -> Iterator[IO[str]]:
        """Reject redirected, nonregular, or foreign-owned lock files."""
        fd = os.open(
            path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK, 0o600
        )
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid():
                raise GpuHandoffBlocked("lock must be a regular same-user file")

            handle = os.fdopen(fd, "r+", encoding="utf-8", closefd=False)
            with handle:
                self._verify_identity(handle, path)
                yield handle
        finally:
            os.close(fd)

    @staticmethod
    def _verify_identity(handle: IO[str], path: Path) -> None:
        owned = os.fstat(handle.fileno())
        current = path.lstat()
        if (owned.st_dev, owned.st_ino) != (current.st_dev, current.st_ino):
            raise GpuHandoffBlocked("lease lock identity changed")

    @staticmethod
    def _try_lock(handle: IO[str]) -> bool:
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
        return True

    @staticmethod
    def _record(handle: IO[str], resource: str, *, released: bool = False) -> None:
        record: dict[str, object] = {
            "resource": resource,
            "pid": os.getpid(),
            "released_at" if released else "acquired_at": datetime.now(UTC).isoformat(),
        }
        # Record Linux PID identity, not just a reusable numeric PID.
        # Missing procfs identity is not a reason to reclaim a lock.
        try:
            fields = Path("/proc/self/stat").read_text().rsplit(")", 1)[1].split()
            record["process_start_ticks"] = int(fields[19])
            record["boot_id"] = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
        except (OSError, ValueError, IndexError):
            record["process_start_ticks"] = None
            record["boot_id"] = None
        if not released:
            handle.seek(0)
            try:
                previous = json.load(handle)
            except (ValueError, UnicodeError):
                previous = None
            if isinstance(previous, dict) and "acquired_at" in previous:
                if "released_at" not in previous:
                    record["previous_unreleased"] = {
                        "pid": previous.get("pid"),
                        "acquired_at": previous.get("acquired_at"),
                        "process_start_ticks": previous.get("process_start_ticks"),
                        "boot_id": previous.get("boot_id"),
                    }
        handle.seek(0)
        handle.truncate()
        json.dump(record, handle, sort_keys=True)
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())

    @property
    def gpu_handoff_marker(self) -> Path:
        return self.root / "gpu_0.handoff.json"

    def _require_no_gpu_handoff(self, resource: str) -> None:
        if self._safe_name(resource) != self._safe_name("gpu:0"):
            return
        try:
            self.gpu_handoff_marker.lstat()
        except FileNotFoundError:
            return
        raise GpuHandoffBlocked("unverified GPU handoff; operator reconciliation required")

    @contextmanager
    def _held(self, handle: IO[str], resource: str) -> Iterator[None]:
        # Check before replacing lock metadata. On rejection, close releases flock.
        self._require_no_gpu_handoff(resource)
        # Closing the descriptor releases the kernel lock even if metadata I/O fails.
        try:
            self._record(handle, resource)
            yield
        finally:
            try:
                self._record(handle, resource, released=True)
            finally:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)

    @contextmanager
    def acquire(
        self,
        resource: str,
        *,
        timeout_seconds: float = 300,
        poll_seconds: float = 0.1,
    ) -> Iterator[Path]:
        self._validate_wait(timeout_seconds, poll_seconds)
        path = self.root / f"{self._safe_name(resource)}.lock"
        deadline = time.monotonic() + timeout_seconds
        with self._open_lock(path) as handle:
            while time.monotonic() < deadline:
                if self._try_lock(handle):
                    self._verify_identity(handle, path)
                    with self._held(handle, resource):
                        yield path
                    return
                time.sleep(max(0.0, min(poll_seconds, deadline - time.monotonic())))
            raise ResourceLeaseTimeout(f"resource lease timed out: {resource}")

    @asynccontextmanager
    async def acquire_async(
        self,
        resource: str,
        *,
        timeout_seconds: float = 300,
        poll_seconds: float = 0.01,
    ) -> AsyncIterator[Path]:
        """Wait without blocking the event loop or creating an orphan lock thread."""
        self._validate_wait(timeout_seconds, poll_seconds)
        path = self.root / f"{self._safe_name(resource)}.lock"
        deadline = time.monotonic() + timeout_seconds
        with self._open_lock(path) as handle:
            while time.monotonic() < deadline:
                if self._try_lock(handle):
                    self._verify_identity(handle, path)
                    with self._held(handle, resource):
                        yield path
                    return
                await asyncio.sleep(max(0.0, min(poll_seconds, deadline - time.monotonic())))
            raise ResourceLeaseTimeout(f"resource lease timed out: {resource}")
