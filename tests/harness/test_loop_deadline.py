from __future__ import annotations

import asyncio
from dataclasses import fields
from typing import Any

import pytest

from loto.harness.contracts import HarnessStatus, LoopLimits, LoopPhase, LoopTask
from loto.harness.loop.controller import EngineeringLoop, LoopCallbacks


@pytest.mark.parametrize("phase", ["observe", "change", "local_test", "review", "judge"])
def test_callback_deadline(phase: str) -> None:
    calls: list[str] = []

    def callback(name: str) -> Any:
        async def inner(task: LoopTask, iteration: int) -> dict[str, Any]:
            calls.append(name)
            if name == phase:
                await asyncio.sleep(10)
            return {"ok": True}

        return inner

    callbacks = LoopCallbacks(
        **{field.name: callback(field.name) for field in fields(LoopCallbacks)}
    )
    task = LoopTask(
        task_id="deadline",
        objective="fixture",
        repository="repo",
        worktree="tree",
        limits=LoopLimits(max_wall_seconds=1),
    )

    async def run() -> None:
        result = await asyncio.wait_for(EngineeringLoop(callbacks).run(task), timeout=4)
        assert result.status == HarnessStatus.FAILED
        assert result.final_phase != LoopPhase.ACCEPT
        if phase == "observe":
            assert calls == ["observe"]
        else:
            assert calls[-1] == "rollback"
            assert calls.count("change") == 1

    asyncio.run(run())


@pytest.mark.parametrize("phase", ["local_test", "review", "judge"])
def test_repeated_failure_budget(phase: str) -> None:
    calls: list[str] = []

    def callback(name: str) -> Any:
        async def inner(task: LoopTask, iteration: int) -> dict[str, Any]:
            calls.append(name)
            if name == phase:
                return {"ok": False, "failure_signature": "same"}
            return {"ok": True}

        return inner

    callbacks = LoopCallbacks(
        **{field.name: callback(field.name) for field in fields(LoopCallbacks)}
    )
    task = LoopTask(
        task_id="repeat",
        objective="fixture",
        repository="repo",
        worktree="tree",
        limits=LoopLimits(max_iterations=5, max_same_failure_repeats=2),
    )
    result = asyncio.run(EngineeringLoop(callbacks).run(task))
    assert result.status == HarnessStatus.FAILED
    assert result.iterations == 2
    assert result.failure_signature == "same"
    assert calls[-1] == "rollback"
