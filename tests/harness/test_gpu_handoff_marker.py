from __future__ import annotations

import asyncio
import subprocess
import sys
from pathlib import Path

import pytest

from loto.harness.resources.delegation import parent_gpu_lease, supervised_gpu_lease
from loto.harness.resources.leases import FileResourceLeaseManager, GpuHandoffBlocked


def _assert_blocked(root: Path) -> None:
    manager = FileResourceLeaseManager(root)
    with pytest.raises(GpuHandoffBlocked), manager.acquire("gpu:0", timeout_seconds=0.1):
        pytest.fail("unverified GPU handoff admitted")
    with pytest.raises(GpuHandoffBlocked), manager.acquire("gpu_0", timeout_seconds=0.1):
        pytest.fail("normalized alias bypassed marker")
    with pytest.raises(GpuHandoffBlocked), parent_gpu_lease(root, timeout_seconds=0.1):
        pytest.fail("parent handoff bypassed marker")

    async def check_async():
        with pytest.raises(GpuHandoffBlocked):
            async with manager.acquire_async("gpu:0", timeout_seconds=0.1):
                pytest.fail("async GPU admission bypassed marker")

    asyncio.run(check_async())
    with manager.acquire("cpu", timeout_seconds=0.1):
        pass


def test_verified_owner_clears_marker(tmp_path: Path) -> None:
    manager = FileResourceLeaseManager(tmp_path)
    with supervised_gpu_lease(tmp_path, timeout_seconds=1) as (_, confirm_safe):
        assert manager.gpu_handoff_marker.is_file()
        confirm_safe()
        assert manager.gpu_handoff_marker.is_file()
    assert not manager.gpu_handoff_marker.exists()
    with manager.acquire("gpu:0", timeout_seconds=1):
        pass


def test_unverified_exit_persists_marker(tmp_path: Path) -> None:
    with supervised_gpu_lease(tmp_path, timeout_seconds=1):
        pass
    _assert_blocked(tmp_path)


def test_exception_after_confirmation_persists_marker(tmp_path: Path) -> None:
    with pytest.raises(RuntimeError, match="synthetic failure"):
        with supervised_gpu_lease(tmp_path, timeout_seconds=1) as (_, confirm_safe):
            confirm_safe()
            raise RuntimeError("synthetic failure")
    _assert_blocked(tmp_path)


def test_abrupt_parent_death_persists_marker(tmp_path: Path) -> None:
    command = """
import os, sys
from pathlib import Path
from loto.harness.resources.delegation import supervised_gpu_lease
with supervised_gpu_lease(Path(sys.argv[1]), timeout_seconds=1):
    os._exit(7)
"""
    result = subprocess.run([sys.executable, "-c", command, str(tmp_path)], timeout=5)
    assert result.returncode == 7
    _assert_blocked(tmp_path)


def test_dangling_marker_is_not_ignored(tmp_path: Path) -> None:
    manager = FileResourceLeaseManager(tmp_path)
    manager.gpu_handoff_marker.symlink_to(tmp_path / "missing")
    _assert_blocked(tmp_path)
