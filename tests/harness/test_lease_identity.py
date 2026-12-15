from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path

import pytest

from loto.harness.resources.leases import FileResourceLeaseManager, GpuHandoffBlocked


@pytest.mark.parametrize("async_mode", [False, True])
def test_lease_rejects_symlink_without_modifying_target(
    tmp_path: Path,
    async_mode: bool,
) -> None:
    manager = FileResourceLeaseManager(tmp_path / "leases")
    protected = tmp_path / "protected"
    protected.write_text("fixture")
    (manager.root / "gpu_0.lock").symlink_to(protected)

    async def acquire() -> None:
        async with manager.acquire_async("gpu:0"):
            pytest.fail("symlink lease admitted")

    with pytest.raises(OSError):
        if async_mode:
            asyncio.run(acquire())
        else:
            with manager.acquire("gpu:0"):
                pytest.fail("symlink lease admitted")
    assert protected.read_text() == "fixture"


def test_lease_rejects_fifo(tmp_path: Path) -> None:
    manager = FileResourceLeaseManager(tmp_path)
    os.mkfifo(tmp_path / "gpu_0.lock")
    with pytest.raises(GpuHandoffBlocked, match="regular same-user"):
        with manager.acquire("gpu:0"):
            pytest.fail("FIFO lease admitted")


def test_lease_records_process_identity(tmp_path: Path) -> None:
    manager = FileResourceLeaseManager(tmp_path)
    with manager.acquire("gpu:0") as path:
        record = json.loads(path.read_text())
        assert record["pid"] == os.getpid()
        assert isinstance(record["process_start_ticks"], int)
        assert record["boot_id"]
        assert "acquired_at" in record
    assert "released_at" in json.loads(path.read_text())


def test_replaced_inode_rejected_before_admission(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    manager = FileResourceLeaseManager(tmp_path)
    path = tmp_path / "gpu_0.lock"
    original = manager._try_lock

    def replace(handle):
        locked = original(handle)
        if locked:
            path.rename(tmp_path / "old.lock")
            path.write_text("replacement")
        return locked

    monkeypatch.setattr(manager, "_try_lock", replace)
    with pytest.raises(GpuHandoffBlocked, match="identity changed"):
        with manager.acquire("gpu:0"):
            pytest.fail("replaced lease admitted")
    assert path.read_text() == "replacement"
