"""Bounded dependency scheduler for the existing EngineeringLoop."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import Literal

from ..contracts import HarnessStatus, LoopPhase, LoopResult, LoopTask


@dataclass(frozen=True)
class ScheduledTask:
    task: LoopTask
    dependencies: tuple[str, ...] = ()
    resource: Literal["cpu", "gpu"] = "cpu"
    writer: bool = True


def validate_dag(tasks: Sequence[ScheduledTask]) -> dict[str, ScheduledTask]:
    nodes = {node.task.task_id: node for node in tasks}
    if len(nodes) != len(tasks) or any(not key.strip() for key in nodes):
        raise ValueError("duplicate or empty task ID")
    for node in tasks:
        if node.resource not in {"cpu", "gpu"}:
            raise ValueError("unknown task resource")
        if len(set(node.dependencies)) != len(node.dependencies):
            raise ValueError("duplicate dependency")
        if any(dep not in nodes for dep in node.dependencies):
            raise ValueError("missing dependency")
    remaining = set(nodes)
    while remaining:
        ready = {key for key in remaining if not remaining.intersection(nodes[key].dependencies)}
        if not ready:
            raise ValueError("cyclic task dependencies")
        remaining -= ready
    return nodes


class TaskScheduler:
    def __init__(self, run: Callable[[LoopTask], Awaitable[LoopResult]], *, cpu_slots: int = 8):
        if not 1 <= cpu_slots <= 8:
            raise ValueError("cpu_slots must be between 1 and 8")
        self.run = run
        self.cpu_slots = cpu_slots
        self._session = asyncio.Lock()

    async def execute(
        self,
        tasks: Sequence[ScheduledTask],
        *,
        completed: dict[str, LoopResult] | None = None,
    ) -> dict[str, LoopResult]:
        nodes = validate_dag(tasks)
        restored = dict(completed or {})
        if restored:
            from .resume import _validate_results

            _validate_results(tasks, restored)
        async with self._session:
            return await self._execute(nodes, restored)

    async def _execute(
        self,
        nodes: dict[str, ScheduledTask],
        results: dict[str, LoopResult],
    ) -> dict[str, LoopResult]:
        pending = set(nodes) - results.keys()
        active: dict[str, asyncio.Task[LoopResult]] = {}

        def failure(key: str, status: HarnessStatus, signature: str) -> LoopResult:
            return LoopResult(
                task_id=key,
                status=status,
                final_phase=LoopPhase.FAILED,
                iterations=0,
                events=[],
                failure_signature=signature,
            )

        async def invoke(key: str) -> LoopResult:
            try:
                result = await self.run(nodes[key].task)
                if result.task_id != key:
                    return failure(key, HarnessStatus.FAILED, "task_identity_mismatch")
                if (
                    result.status == HarnessStatus.VERIFIED
                    and result.final_phase != LoopPhase.ACCEPT
                ):
                    return failure(key, HarnessStatus.FAILED, "invalid_acceptance")
                return result
            except Exception as exc:
                return failure(key, HarnessStatus.FAILED, type(exc).__name__)

        try:
            while pending or active:
                for key in sorted(pending):
                    node = nodes[key]
                    if any(dep not in results for dep in node.dependencies):
                        continue
                    if any(
                        results[dep].status != HarnessStatus.VERIFIED for dep in node.dependencies
                    ):
                        results[key] = failure(key, HarnessStatus.BLOCKED, "dependency_failed")
                        pending.remove(key)
                        continue
                    running = [nodes[item] for item in active]
                    if node.writer and any(item.writer for item in running):
                        continue
                    if node.resource == "gpu" and any(item.resource == "gpu" for item in running):
                        continue
                    if (
                        node.resource == "cpu"
                        and sum(item.resource == "cpu" for item in running) >= self.cpu_slots
                    ):
                        continue
                    active[key] = asyncio.create_task(invoke(key))
                    pending.remove(key)
                if not active:
                    if pending:
                        continue
                    break
                done, _ = await asyncio.wait(active.values(), return_when=asyncio.FIRST_COMPLETED)
                for key, future in list(active.items()):
                    if future in done:
                        results[key] = future.result()
                        del active[key]
        finally:
            for future in active.values():
                future.cancel()
            if active:
                await asyncio.gather(*active.values(), return_exceptions=True)
        return {key: results[key] for key in nodes}
