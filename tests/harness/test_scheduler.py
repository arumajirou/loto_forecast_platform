from __future__ import annotations

import asyncio
from typing import Literal

import pytest

from loto.harness.contracts import HarnessStatus, LoopPhase, LoopResult, LoopTask
from loto.harness.loop.scheduler import ScheduledTask, TaskScheduler, validate_dag


def node(
    key: str,
    deps: tuple[str, ...] = (),
    *,
    writer: bool = False,
    resource: Literal["cpu", "gpu"] = "cpu",
) -> ScheduledTask:
    return ScheduledTask(
        LoopTask(task_id=key, objective="fixture", repository="repo", worktree="tree"),
        deps,
        resource=resource,
        writer=writer,
    )


def result(task: LoopTask, ok: bool = True) -> LoopResult:
    return LoopResult(
        task_id=task.task_id,
        status=HarnessStatus.VERIFIED if ok else HarnessStatus.FAILED,
        final_phase=LoopPhase.ACCEPT if ok else LoopPhase.FAILED,
        iterations=1,
        events=[],
    )


@pytest.mark.parametrize(
    "tasks",
    [
        [node("a"), node("a")],
        [node("a", ("missing",))],
        [node("a", ("a",))],
        [node("a", ("b",)), node("b", ("a",))],
        [node("a", ("b", "b")), node("b")],
    ],
)
def test_invalid_graph(tasks: list[ScheduledTask]) -> None:
    with pytest.raises(ValueError):
        validate_dag(tasks)


def test_dependency_failure_only_blocks_descendants() -> None:
    calls: list[str] = []

    async def run(task: LoopTask) -> LoopResult:
        calls.append(task.task_id)
        return result(task, task.task_id != "a")

    tasks = [node("a"), node("b", ("a",)), node("c", ("b",)), node("d")]
    out = asyncio.run(TaskScheduler(run).execute(tasks))
    assert set(calls) == {"a", "d"}
    assert out["a"].status == HarnessStatus.FAILED
    assert out["b"].status == out["c"].status == HarnessStatus.BLOCKED
    assert out["d"].status == HarnessStatus.VERIFIED


def test_dependencies_complete_before_execution() -> None:
    finished: set[str] = set()

    async def run(task: LoopTask) -> LoopResult:
        if task.task_id == "c":
            assert finished == {"a", "b"}
        await asyncio.sleep(0)
        finished.add(task.task_id)
        return result(task)

    out = asyncio.run(TaskScheduler(run).execute([node("c", ("a", "b")), node("a"), node("b")]))
    assert all(value.status == HarnessStatus.VERIFIED for value in out.values())


def test_resource_limits() -> None:
    tasks = [node(f"cpu-{i}") for i in range(12)]
    tasks += [node(f"gpu-{i}", resource="gpu") for i in range(4)]
    tasks += [node(f"writer-{i}", writer=True) for i in range(4)]
    by_id = {entry.task.task_id: entry for entry in tasks}
    running: set[str] = set()
    peak_cpu = 0

    async def run(task: LoopTask) -> LoopResult:
        nonlocal peak_cpu
        running.add(task.task_id)
        try:
            active = [by_id[key] for key in running]
            cpu = sum(entry.resource == "cpu" for entry in active)
            peak_cpu = max(cpu, peak_cpu)
            assert cpu <= 8
            assert sum(entry.resource == "gpu" for entry in active) <= 1
            assert sum(entry.writer for entry in active) <= 1
            await asyncio.sleep(0.01)
            return result(task)
        finally:
            running.remove(task.task_id)

    out = asyncio.run(TaskScheduler(run).execute(tasks))
    assert all(value.status == HarnessStatus.VERIFIED for value in out.values())
    assert peak_cpu == 8
    assert not running


def test_invalid_result_identity_blocks_child() -> None:
    async def run(task: LoopTask) -> LoopResult:
        return result(node("wrong").task)

    out = asyncio.run(TaskScheduler(run).execute([node("a"), node("b", ("a",))]))
    assert out["a"].status == HarnessStatus.FAILED
    assert out["b"].status == HarnessStatus.BLOCKED
