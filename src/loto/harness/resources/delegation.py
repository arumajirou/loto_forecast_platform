"""Experimental Linux direct-child GPU delegation for cooperating processes.

Not wired to production callers. The parent must not use the GPU concurrently
with its delegated child, and must wait for all child work before restoration.
"""

from __future__ import annotations

import fcntl
import json
import os
import stat
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

from .leases import FileResourceLeaseManager, ResourceLeaseTimeout


class GpuDelegationError(RuntimeError):
    """The inherited descriptor does not authorize a delegated slot."""


_RESOURCE = "gpu:0"
_SLOT = "gpu:0:delegated-slot"
_PROTOCOL = 1


@contextmanager
def parent_gpu_lease(root: Path, *, timeout_seconds: float = 300) -> Iterator[int]:
    """Hold the normal GPU lock and yield an FD for explicit Popen pass_fds.

    Release by closing, never LOCK_UN: an inherited open file description
    must keep the exclusion alive even if the parent's scope ends first.
    The normal lease metadata may retain an unreleased diagnostic record.
    """
    if not root.is_absolute():
        raise ValueError("GPU lease root must be absolute")
    manager = FileResourceLeaseManager(root.resolve())
    path = manager.root / f"{manager._safe_name(_RESOURCE)}.lock"
    manager._validate_wait(timeout_seconds, 0.1)
    # Retain the manager's normal path and metadata format. Do not follow a
    # substituted symlink or create an inheritable descriptor by default.
    fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    with os.fdopen(fd, "r+", encoding="utf-8") as handle:
        info = os.fstat(handle.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid():
            raise GpuDelegationError("GPU lock must be a regular same-user file")
        deadline = time.monotonic() + timeout_seconds
        while time.monotonic() < deadline:
            if manager._try_lock(handle):
                manager._require_no_gpu_handoff(_RESOURCE)
                manager._record(handle, _RESOURCE)
                handle.seek(0)
                record = json.load(handle)
                record["delegation_protocol"] = _PROTOCOL
                handle.seek(0)
                handle.truncate()
                json.dump(record, handle, sort_keys=True)
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
                yield handle.fileno()
                return
            time.sleep(max(0.0, min(0.1, deadline - time.monotonic())))
        raise ResourceLeaseTimeout(f"resource lease timed out: {_RESOURCE}")


def _validate_parent_fd(root: Path, fd: int, parent_pid: int) -> None:
    if fd < 3 or parent_pid <= 1 or os.getppid() != parent_pid:
        raise GpuDelegationError("delegation requires the live direct parent")
    path = root / f"{FileResourceLeaseManager._safe_name(_RESOURCE)}.lock"
    try:
        inherited = os.fstat(fd)
        expected = path.stat(follow_symlinks=False)
        if (
            not stat.S_ISREG(expected.st_mode)
            or inherited.st_uid != os.getuid()
            or (inherited.st_dev, inherited.st_ino) != (expected.st_dev, expected.st_ino)
        ):
            raise GpuDelegationError("inherited GPU descriptor identity mismatch")
        with path.open("r", encoding="utf-8") as probe:
            # An unlocked stale descriptor is not a delegation. The independent
            # description must be excluded while the inherited one is accepted.
            try:
                fcntl.flock(probe.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                pass
            else:
                raise GpuDelegationError("parent GPU lock is not held")
            record = json.load(probe)
        if (
            record.get("pid") != parent_pid
            or record.get("resource") != _RESOURCE
            or record.get("delegation_protocol") != _PROTOCOL
        ):
            raise GpuDelegationError("GPU lock metadata does not match direct parent")
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except (OSError, ValueError, AttributeError) as exc:
        raise GpuDelegationError("invalid inherited GPU lock descriptor") from exc


@contextmanager
def delegated_gpu_slot(
    root: Path, fd: int, *, parent_pid: int, timeout_seconds: float = 300
) -> Iterator[None]:
    """Serialize direct-child work without independently reacquiring gpu:0.

    This is a same-user cooperating-process contract, not an OS security
    sandbox. No environment-variable bypass or automatic FD propagation.
    """
    if not root.is_absolute():
        raise ValueError("GPU lease root must be absolute")
    manager = FileResourceLeaseManager(root.resolve())
    _validate_parent_fd(manager.root, fd, parent_pid)
    duplicate = os.dup(fd)
    try:
        with manager.acquire(_SLOT, timeout_seconds=timeout_seconds):
            _validate_parent_fd(manager.root, duplicate, parent_pid)
            yield
    finally:
        # Never explicitly unlock the shared parent open file description.
        os.close(duplicate)


def _sync_directory(root: Path) -> None:
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


@contextmanager
def supervised_gpu_lease(
    root: Path, *, timeout_seconds: float = 300
) -> Iterator[tuple[int, Callable[[], None]]]:
    """Persist an incomplete handoff until its owner explicitly verifies cleanup.

    The marker is created while holding the normal GPU lock, before any runtime
    change. A crash or unverified exit leaves it in place. Cooperating normal
    GPU acquisitions must refuse it; CPU and delegated child slots are unaffected.
    Only the creating context may remove it on a verified normal exit.
    """
    if not root.is_absolute():
        raise ValueError("GPU lease root must be absolute")
    root = root.resolve()
    with parent_gpu_lease(root, timeout_seconds=timeout_seconds) as fd:
        marker = FileResourceLeaseManager(root).gpu_handoff_marker
        marker_fd = os.open(marker, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
        owner = os.getpid()
        with os.fdopen(marker_fd, "w", encoding="utf-8") as handle:
            identity = os.fstat(handle.fileno())
            json.dump({"protocol": _PROTOCOL, "pid": owner}, handle, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        _sync_directory(root)
        verified = False

        def confirm_safe() -> None:
            nonlocal verified
            if os.getpid() != owner:
                raise GpuDelegationError("handoff marker can only be confirmed by its owner")
            verified = True

        yield fd, confirm_safe
        if verified:
            if os.getpid() != owner:
                raise GpuDelegationError("handoff marker can only be removed by its owner")
            current = marker.lstat()
            if (current.st_dev, current.st_ino) != (identity.st_dev, identity.st_ino):
                raise GpuDelegationError("handoff marker identity changed")
            marker.unlink()
            _sync_directory(root)
