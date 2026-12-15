from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
from dataclasses import fields
from typing import Any

import pytest

from loto.harness.contracts import HarnessStatus, LoopLimits, LoopTask
from loto.harness.loop.budget import SessionBudget
from loto.harness.loop.controller import EngineeringLoop, LoopCallbacks
from loto.harness.loop.scheduler import ScheduledTask, TaskScheduler


def test_global_repair_limit_under_contention() -> None:
    budget = SessionBudget()
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda i: budget.reserve("repair", str(i)), range(60)))
    assert sum(results) == 20
    assert budget.snapshot()["counts"] == {"repair": 20}


def test_per_task_and_other_budgets() -> None:
    budget = SessionBudget()
    assert all(budget.reserve("repair", "a") for _ in range(5))
    assert not budget.reserve("repair", "a")
    assert budget.reserve("repair", "b")
    assert all(budget.reserve("skill", "a") for _ in range(3))
    assert not budget.reserve("skill", "b")
    assert all(budget.reserve("transient", "a") for _ in range(2))
    assert not budget.reserve("transient", "a")
    assert budget.reserve("transient", "b")
    assert all(budget.reserve("experiment", "a") for _ in range(12))
    assert not budget.reserve("experiment", "b")


@pytest.mark.parametrize(
    "kwargs",
    [
        {"max_repairs": 21},
        {"max_task_repairs": 6},
        {"max_wall_seconds": 7201},
        {"max_skill_improvements": 4},
        {"max_transient_retries": 3},
        {"max_experiments": 13},
    ],
)
def test_policy_limits_cannot_be_raised(kwargs: dict[str, int]) -> None:
    with pytest.raises(ValueError):
        SessionBudget(**kwargs)


def test_scheduler_shares_repair_budget() -> None:
    budget = SessionBudget(max_repairs=2)
    changes: list[str] = []

    def callback(name: str) -> Any:
        async def inner(task: LoopTask, iteration: int) -> dict[str, Any]:
            if name == "change":
                changes.append(task.task_id)
            if name == "local_test":
                return {"ok": False}
            return {"ok": True}

        return inner

    callbacks = LoopCallbacks(
        **{field.name: callback(field.name) for field in fields(LoopCallbacks)}
    )
    loop = EngineeringLoop(callbacks, budget=budget)
    tasks = [
        ScheduledTask(
            LoopTask(
                task_id=str(i),
                objective="fixture",
                repository="repo",
                worktree="tree",
                limits=LoopLimits(max_iterations=5),
            ),
            writer=False,
        )
        for i in range(4)
    ]
    results = asyncio.run(TaskScheduler(loop.run).execute(tasks))
    assert len(changes) == 6
    assert budget.snapshot()["counts"] == {"repair": 2}
    assert all(result.status == HarnessStatus.FAILED for result in results.values())
    assert all(result.failure_signature == "repair_budget_exhausted" for result in results.values())
