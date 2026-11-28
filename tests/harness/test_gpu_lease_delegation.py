from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from loto.harness.resources.delegation import parent_gpu_lease
from loto.harness.resources.leases import FileResourceLeaseManager, ResourceLeaseTimeout

_CHILD = """
import sys, time
from pathlib import Path
from loto.harness.resources.delegation import delegated_gpu_slot
root, fd, owner, marker, release = sys.argv[1:]
with delegated_gpu_slot(Path(root), int(fd), parent_pid=int(owner), timeout_seconds=0.3):
    if marker:
        Path(marker).touch()
        deadline = time.monotonic() + 8
        while not Path(release).exists():
            if time.monotonic() >= deadline:
                raise TimeoutError('test release signal missing')
            time.sleep(0.02)
"""


def _spawn(root: Path, fd: int, marker: str = "", release: str = "") -> subprocess.Popen[str]:
    return subprocess.Popen(
        [sys.executable, "-c", _CHILD, str(root), str(fd), str(os.getpid()), marker, release],
        pass_fds=(fd,),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )


def _wait_marker(marker: Path, child: subprocess.Popen[str]) -> None:
    deadline = time.monotonic() + 5
    while not marker.exists():
        if child.poll() is not None or time.monotonic() >= deadline:
            pytest.fail("delegated child did not acquire its slot")
        time.sleep(0.02)


def _finish(child: subprocess.Popen[str]) -> None:
    try:
        _, stderr = child.communicate(timeout=5)
    except subprocess.TimeoutExpired:
        child.kill()
        child.communicate(timeout=5)
        raise
    assert child.returncode == 0, stderr


def test_direct_child_excludes_independent_gpu_lease(tmp_path: Path) -> None:
    manager = FileResourceLeaseManager(tmp_path)
    with parent_gpu_lease(tmp_path, timeout_seconds=1) as fd:
        with pytest.raises(ResourceLeaseTimeout), manager.acquire("gpu:0", timeout_seconds=0.1):
            pytest.fail("independent GPU acquired during delegation")
        _finish(_spawn(tmp_path, fd))
    with manager.acquire("gpu:0", timeout_seconds=1):
        pass


def test_siblings_serialize_and_inherited_fd_outlives_parent_scope(tmp_path: Path) -> None:
    marker = tmp_path / "entered"
    release = tmp_path / "release"
    manager = FileResourceLeaseManager(tmp_path)
    child = None
    try:
        with parent_gpu_lease(tmp_path, timeout_seconds=1) as fd:
            child = _spawn(tmp_path, fd, str(marker), str(release))
            _wait_marker(marker, child)
            sibling = _spawn(tmp_path, fd)
            _, stderr = sibling.communicate(timeout=5)
            assert sibling.returncode != 0 and "ResourceLeaseTimeout" in stderr
        with pytest.raises(ResourceLeaseTimeout), manager.acquire("gpu:0", timeout_seconds=0.1):
            pytest.fail("parent close released a live child's exclusion")
    finally:
        release.touch()
        if child is not None:
            _finish(child)
    with manager.acquire("gpu:0", timeout_seconds=1):
        pass


def test_independently_opened_fd_cannot_borrow_parent_lock(tmp_path: Path) -> None:
    with parent_gpu_lease(tmp_path, timeout_seconds=1):
        with (tmp_path / "gpu_0.lock").open("r+") as unrelated:
            child = _spawn(tmp_path, unrelated.fileno())
            _, stderr = child.communicate(timeout=5)
            assert child.returncode != 0 and "GpuDelegationError" in stderr


def test_stale_unlocked_fd_cannot_delegate(tmp_path: Path) -> None:
    with parent_gpu_lease(tmp_path, timeout_seconds=1):
        pass
    with (tmp_path / "gpu_0.lock").open("r+") as stale:
        child = _spawn(tmp_path, stale.fileno())
        _, stderr = child.communicate(timeout=5)
        assert child.returncode != 0 and "GpuDelegationError" in stderr


def test_normal_lock_metadata_is_not_delegation(tmp_path: Path) -> None:
    manager = FileResourceLeaseManager(tmp_path)
    with (tmp_path / "gpu_0.lock").open("a+") as handle:
        assert manager._try_lock(handle)
        manager._record(handle, "gpu:0")
        child = _spawn(tmp_path, handle.fileno())
        _, stderr = child.communicate(timeout=5)
        assert child.returncode != 0 and "GpuDelegationError" in stderr


def test_abrupt_owner_exit_without_child_releases_kernel_lock(tmp_path: Path) -> None:
    command = (
        "import os,sys; from pathlib import Path; "
        "from loto.harness.resources.delegation import parent_gpu_lease; "
        "lease=parent_gpu_lease(Path(sys.argv[1])); lease.__enter__(); os._exit(0)"
    )
    result = subprocess.run([sys.executable, "-c", command, str(tmp_path)], timeout=5)
    assert result.returncode == 0
    assert (tmp_path / "gpu_0.lock").is_file()
    with FileResourceLeaseManager(tmp_path).acquire("gpu:0", timeout_seconds=1):
        pass


def test_explicit_admission_delegation_excludes_independent_work(tmp_path: Path) -> None:
    root = tmp_path / "loto-harness" / "leases"
    command = """
import os, sys
from loto.harness.resources.admission import SharedGpuAdmission
admission = SharedGpuAdmission(delegated_fd=int(sys.argv[1]), delegated_parent_pid=os.getppid())
lease = admission.acquire(True, 1, lambda _: object())
admission.release(lease, lambda _: None)
"""
    with parent_gpu_lease(root, timeout_seconds=1) as fd:
        result = subprocess.run(
            [sys.executable, "-c", command, str(fd)],
            env=dict(os.environ, XDG_STATE_HOME=str(tmp_path)),
            pass_fds=(fd,),
            capture_output=True,
            text=True,
            timeout=5,
        )
        assert result.returncode == 0, result.stderr
        with (
            pytest.raises(ResourceLeaseTimeout),
            FileResourceLeaseManager(root).acquire("gpu:0", timeout_seconds=0.1),
        ):
            pytest.fail("parent GPU lock was released by child admission")
    with FileResourceLeaseManager(root).acquire("gpu:0", timeout_seconds=1):
        pass


def test_admission_rejects_incomplete_delegation() -> None:
    from loto.harness.resources.admission import SharedGpuAdmission

    with pytest.raises(ValueError, match="both"):
        SharedGpuAdmission(delegated_fd=3)
    with pytest.raises(ValueError, match="invalid delegated FD"):
        SharedGpuAdmission(delegated_fd=1, delegated_parent_pid=os.getpid())


def test_owner_death_with_live_child_keeps_gpu_excluded(tmp_path: Path) -> None:
    marker = tmp_path / "entered"
    release = tmp_path / "release"
    owner_script = """
import os, subprocess, sys
from pathlib import Path
from loto.harness.resources.delegation import parent_gpu_lease
root, marker, release, code = sys.argv[1:]
with parent_gpu_lease(Path(root), timeout_seconds=1) as fd:
    child = subprocess.Popen(
        [sys.executable, '-c', code, root, str(fd), str(os.getpid()), marker, release],
        pass_fds=(fd,),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    child.wait(timeout=12)
"""
    owner = subprocess.Popen(
        [sys.executable, "-c", owner_script, str(tmp_path), str(marker), str(release), _CHILD]
    )
    manager = FileResourceLeaseManager(tmp_path)
    try:
        _wait_marker(marker, owner)
        owner.kill()
        owner.wait(timeout=5)
        with pytest.raises(ResourceLeaseTimeout), manager.acquire("gpu:0", timeout_seconds=0.1):
            pytest.fail("owner death released a live child's exclusion")
    finally:
        release.touch()
        if owner.poll() is None:
            owner.kill()
            owner.wait(timeout=5)
    with manager.acquire("gpu:0", timeout_seconds=5):
        pass
