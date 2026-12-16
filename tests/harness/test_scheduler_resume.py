from __future__ import annotations

import asyncio
from dataclasses import FrozenInstanceError
from pathlib import Path

import pytest

from loto.harness.contracts import HarnessStatus, LoopEvent, LoopPhase, LoopResult, LoopTask
from loto.harness.loop.budget import SessionBudget
from loto.harness.loop.resume import load_snapshot, save_snapshot
from loto.harness.loop.scheduler import ScheduledTask, TaskScheduler

HEAD = "a" * 40
POLICY = "fixture-v1"


def node(key: str, deps: tuple[str, ...] = ()) -> ScheduledTask:
    return ScheduledTask(
        LoopTask(task_id=key, objective="fixture", repository="repo", worktree="tree"),
        dependencies=deps,
    )


def accepted(key: str) -> LoopResult:
    return LoopResult(
        task_id=key,
        status=HarnessStatus.VERIFIED,
        final_phase=LoopPhase.ACCEPT,
        iterations=1,
        events=[
            LoopEvent(
                sequence=1, phase=LoopPhase.ACCEPT, status=HarnessStatus.VERIFIED, summary="fixture"
            )
        ],
    )


def test_budget_restore_preserves_counts_and_time() -> None:
    budget = SessionBudget(max_repairs=2)
    assert budget.reserve("repair", "a")
    restored = SessionBudget.restore(budget.snapshot())
    assert restored.deadline <= budget.deadline + 0.01
    assert restored.reserve("repair", "b")
    assert not restored.reserve("repair", "c")


def test_budget_policy_is_immutable() -> None:
    with pytest.raises(FrozenInstanceError):
        SessionBudget().max_repairs = 21


def test_budget_restore_rejects_inconsistent_counts() -> None:
    budget = SessionBudget()
    assert budget.reserve("repair", "a")
    snapshot = budget.snapshot()
    snapshot["counts"] = {"repair": 2}
    with pytest.raises(ValueError, match="inconsistent"):
        SessionBudget.restore(snapshot)


def test_resume_only_runs_unfinished_tasks(tmp_path: Path) -> None:
    tasks = [node("a"), node("b", ("a",))]
    budget = SessionBudget()
    assert budget.reserve("repair", "a")
    path = tmp_path / "resume.json"
    digest = save_snapshot(
        path, tasks, {"a": accepted("a")}, budget, expected_head=HEAD, policy_revision=POLICY
    )
    restored, results = load_snapshot(
        path, tasks, expected_sha256=digest, expected_head=HEAD, policy_revision=POLICY
    )
    calls: list[str] = []

    async def run(task: LoopTask) -> LoopResult:
        calls.append(task.task_id)
        return accepted(task.task_id)

    out = asyncio.run(TaskScheduler(run).execute(tasks, completed=results))
    assert calls == ["b"]
    assert set(out) == {"a", "b"}
    assert restored.snapshot()["counts"] == {"repair": 1}


@pytest.mark.parametrize("change", ["digest", "head", "policy", "dag"])
def test_resume_rejects_changed_identity(tmp_path: Path, change: str) -> None:
    tasks = [node("a")]
    path = tmp_path / "resume.json"
    digest = save_snapshot(
        path, tasks, {}, SessionBudget(), expected_head=HEAD, policy_revision=POLICY
    )
    with pytest.raises(ValueError):
        load_snapshot(
            path,
            [node("b")] if change == "dag" else tasks,
            expected_sha256="0" * 64 if change == "digest" else digest,
            expected_head="b" * 40 if change == "head" else HEAD,
            policy_revision="other" if change == "policy" else POLICY,
        )


def test_resume_rejects_missing_dependency(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="dependency"):
        save_snapshot(
            tmp_path / "resume.json",
            [node("a"), node("b", ("a",))],
            {"b": accepted("b")},
            SessionBudget(),
            expected_head=HEAD,
            policy_revision=POLICY,
        )


def test_resume_rejects_unsubstantiated_acceptance(tmp_path: Path) -> None:
    result = accepted("a").model_copy(update={"events": []})
    with pytest.raises(ValueError, match="acceptance evidence"):
        save_snapshot(
            tmp_path / "resume.json",
            [node("a")],
            {"a": result},
            SessionBudget(),
            expected_head=HEAD,
            policy_revision=POLICY,
        )
