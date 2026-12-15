from __future__ import annotations

import asyncio
from dataclasses import fields
from typing import Any

import pytest

from loto.harness.contracts import LoopTask
from loto.harness.loop.controller import EngineeringLoop, LoopCallbacks


@pytest.mark.parametrize("phase", ["observe", "change", "local_test", "judge", "rollback"])
def test_cancellation_rollback_once(phase: str) -> None:
    async def scenario() -> None:
        entered = asyncio.Event()
        rollback_started = asyncio.Event()
        release = asyncio.Event()
        calls: list[str] = []

        def callback(name: str) -> Any:
            async def inner(task: LoopTask, iteration: int) -> dict[str, Any]:
                calls.append(name)
                if name == "rollback":
                    rollback_started.set()
                    if phase == "rollback":
                        entered.set()
                    await release.wait()
                    return {"ok": True}
                if name == phase:
                    entered.set()
                    await asyncio.Event().wait()
                if phase == "rollback" and name == "change":
                    return {"ok": False}
                return {"ok": True}
            return inner

        callbacks = LoopCallbacks(
            **{field.name: callback(field.name) for field in fields(LoopCallbacks)}
        )
        task = LoopTask(task_id="cancel", objective="fixture", repository="repo",
                        worktree="tree")
        worker = asyncio.create_task(EngineeringLoop(callbacks).run(task))
        await asyncio.wait_for(entered.wait(), timeout=2)
        worker.cancel()
        if phase != "observe":
            await asyncio.wait_for(rollback_started.wait(), timeout=2)
            worker.cancel()
            await asyncio.sleep(0)
            assert not worker.done()
            release.set()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(worker, timeout=2)
        assert calls.count("rollback") == (0 if phase == "observe" else 1)

    asyncio.run(scenario())


def test_failed_cancellation_rollback_is_not_silent() -> None:
    async def scenario() -> None:
        entered = asyncio.Event()

        def callback(name: str) -> Any:
            async def inner(task: LoopTask, iteration: int) -> dict[str, Any]:
                if name == "change":
                    entered.set()
                    await asyncio.Event().wait()
                return {"ok": name != "rollback"}
            return inner

        callbacks = LoopCallbacks(
            **{field.name: callback(field.name) for field in fields(LoopCallbacks)}
        )
        task = LoopTask(task_id="cancel", objective="fixture", repository="repo",
                        worktree="tree")
        worker = asyncio.create_task(EngineeringLoop(callbacks).run(task))
        await asyncio.wait_for(entered.wait(), timeout=2)
        worker.cancel()
        with pytest.raises(RuntimeError, match="rollback failed"):
            await asyncio.wait_for(worker, timeout=2)

    asyncio.run(scenario())
