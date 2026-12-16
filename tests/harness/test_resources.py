import asyncio
import json
import subprocess
import sys
from pathlib import Path

import pytest

from loto.harness.resources.leases import FileResourceLeaseManager
from loto.harness.resources.scheduler import ResourceScheduler


def test_scheduler_preserves_gpu_limit() -> None:
    async def scenario() -> None:
        scheduler = ResourceScheduler(cpu_workers=8, llm_gpu_slots=1, embedding_gpu_slots=1)

        async def task() -> None:
            async with scheduler.slot("llm_gpu"):
                await asyncio.sleep(0.01)

        await asyncio.gather(*(task() for _ in range(5)))
        assert scheduler.snapshot()["llm_gpu"]["peak"] == 1

    asyncio.run(scenario())


def test_file_lease_records_release(tmp_path: Path) -> None:
    manager = FileResourceLeaseManager(tmp_path)
    with manager.acquire("gpu:0", timeout_seconds=1) as path:
        data = json.loads(path.read_text())
        assert data["resource"] == "gpu:0"
    assert "released_at" in json.loads(path.read_text())


def test_file_lease_rejects_invalid_timeout(tmp_path: Path) -> None:
    manager = FileResourceLeaseManager(tmp_path)
    with pytest.raises(ValueError):
        with manager.acquire("gpu", timeout_seconds=0):
            pass


def test_gpu_roles_do_not_overlap() -> None:
    async def scenario() -> None:
        scheduler = ResourceScheduler()
        active = 0
        peak = 0

        async def task(resource: str) -> None:
            nonlocal active, peak
            async with scheduler.slot(resource):
                active += 1
                peak = max(peak, active)
                await asyncio.sleep(0.01)
                active -= 1

        await asyncio.gather(task("llm_gpu"), task("embedding_gpu"))
        assert peak == 1

    asyncio.run(scenario())


def test_gpu_forecast_role_and_limits() -> None:
    async def scenario() -> None:
        scheduler = ResourceScheduler()
        async with scheduler.slot("forecast_gpu"):
            assert scheduler.snapshot()["forecast_gpu"]["active"] == 1

    asyncio.run(scenario())
    with pytest.raises(ValueError):
        ResourceScheduler(cpu_workers=9)
    with pytest.raises(ValueError):
        ResourceScheduler(llm_gpu_slots=2)


def test_gpu_separate_schedulers_timeout_and_cancel(tmp_path: Path) -> None:
    async def scenario() -> None:
        a = ResourceScheduler(lease_root=tmp_path)
        b = ResourceScheduler(lease_root=tmp_path)
        async with a.slot("llm_gpu"):
            with pytest.raises(TimeoutError):
                async with b.slot("embedding_gpu", timeout_seconds=0.03):
                    pytest.fail("entered a held GPU lease")
            entered = asyncio.Event()

            async def waiter() -> None:
                async with b.slot("forecast_gpu"):
                    entered.set()

            task = asyncio.create_task(waiter())
            await asyncio.sleep(0.02)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            assert not entered.is_set()
        async with b.slot("forecast_gpu", timeout_seconds=0.3):
            pass

    asyncio.run(scenario())


def test_gpu_release_after_exception(tmp_path: Path) -> None:
    async def scenario() -> None:
        scheduler = ResourceScheduler(lease_root=tmp_path)
        with pytest.raises(RuntimeError):
            async with scheduler.slot("llm_gpu"):
                raise RuntimeError("injected")
        async with scheduler.slot("embedding_gpu", timeout_seconds=0.2):
            pass
        assert scheduler.snapshot()["llm_gpu"]["active"] == 0

    asyncio.run(scenario())


def test_process_death_releases_gpu_lease(tmp_path: Path) -> None:
    script = (
        "import sys,time; from loto.harness.resources.leases import FileResourceLeaseManager; "
        'm=FileResourceLeaseManager(sys.argv[1]); c=m.acquire("gpu:0"); c.__enter__(); '
        'print("locked",flush=True); time.sleep(60)'
    )
    other_worktree = tmp_path / "other"
    other_worktree.mkdir()
    child = subprocess.Popen(
        [sys.executable, "-c", script, str(tmp_path)],
        cwd=other_worktree,
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert child.stdout is not None
        assert child.stdout.readline().strip() == "locked"

        async def scenario() -> None:
            scheduler = ResourceScheduler(lease_root=tmp_path)
            with pytest.raises(TimeoutError):
                async with scheduler.slot("forecast_gpu", timeout_seconds=0.03):
                    pytest.fail("entered another process's lease")
            child.kill()
            child.wait(timeout=5)
            async with scheduler.slot("forecast_gpu", timeout_seconds=0.3):
                record = json.loads((tmp_path / "gpu_0.lock").read_text())
                assert record["previous_unreleased"]["pid"] == child.pid

        asyncio.run(scenario())
    finally:
        if child.poll() is None:
            child.kill()
        child.wait(timeout=5)
        if child.stdout is not None:
            child.stdout.close()
