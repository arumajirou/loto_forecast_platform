from __future__ import annotations

import asyncio
from dataclasses import fields
from typing import Any

import pytest

from loto.harness.contracts import HarnessStatus, LoopLimits, LoopPhase, LoopResult, LoopTask
from loto.harness.loop.controller import EngineeringLoop, LoopCallbacks


def run_case(overrides: dict[str, Any]) -> tuple[LoopResult, list[str]]:
    calls: list[str] = []

    def callback(name: str) -> Any:
        async def inner(task: LoopTask, iteration: int) -> Any:
            calls.append(name)
            value = overrides.get(name, {"ok": True})
            if isinstance(value, Exception):
                raise value
            return value

        return inner

    callbacks = LoopCallbacks(
        **{field.name: callback(field.name) for field in fields(LoopCallbacks)}
    )
    task = LoopTask(
        task_id="gate",
        objective="fixture",
        repository="repo",
        worktree="tree",
        limits=LoopLimits(max_iterations=1),
    )
    return asyncio.run(EngineeringLoop(callbacks).run(task)), calls


@pytest.mark.parametrize(
    "phase", ["observe", "diagnose", "plan", "checkpoint", "change", "measure"]
)
@pytest.mark.parametrize("payload", [{}, {"ok": False}, {"ok": True, "status": "FAILED"}])
def test_gate_requires_explicit_success(phase: str, payload: dict[str, Any]) -> None:
    result, calls = run_case({phase: payload})
    assert result.status == HarnessStatus.FAILED
    assert "judge" not in calls
    event = next(e for e in result.events if e.phase.value == phase.upper())
    assert event.status != HarnessStatus.VERIFIED
    if phase in {"change", "measure"}:
        assert calls[-1] == "rollback"
        assert result.final_phase == LoopPhase.ROLLBACK
    else:
        assert "change" not in calls
        assert "rollback" not in calls


@pytest.mark.parametrize("phase", ["local_test", "review", "judge"])
@pytest.mark.parametrize("payload", [{"ok": True, "status": "BLOCKED"}, {"ok": False}, {}])
def test_later_gate_rejects_conflicting_status(phase: str, payload: dict[str, Any]) -> None:
    result, calls = run_case({phase: payload})
    assert result.status == HarnessStatus.FAILED
    assert result.final_phase == LoopPhase.ROLLBACK
    assert calls[-1] == "rollback"
    assert all(e.phase != LoopPhase.ACCEPT for e in result.events)
    event = next(e for e in result.events if e.phase.value == phase.upper())
    assert event.status != HarnessStatus.VERIFIED


@pytest.mark.parametrize(
    "payload", [None, [], {"ok": True, "status": "invalid"}, {"ok": True, "evidence": 1}]
)
def test_malformed_measurement_cannot_accept(payload: Any) -> None:
    result, calls = run_case({"measure": payload})
    assert result.status == HarnessStatus.FAILED
    assert result.final_phase == LoopPhase.ROLLBACK
    assert "judge" not in calls


@pytest.mark.parametrize("phase", ["observe", "change", "measure", "judge"])
def test_callback_exception_is_fail_closed(phase: str) -> None:
    result, calls = run_case({phase: RuntimeError("synthetic exception detail")})
    assert result.status == HarnessStatus.FAILED
    assert "synthetic exception detail" not in result.model_dump_json()
    if phase == "observe":
        assert "change" not in calls
        assert "rollback" not in calls
    else:
        assert calls[-1] == "rollback"


@pytest.mark.parametrize(
    "payload", [{}, {"ok": False}, {"ok": True, "status": "FAILED"}, RuntimeError("fixture")]
)
def test_failed_rollback_is_not_reported_as_completed(payload: Any) -> None:
    result, calls = run_case({"change": {"ok": False}, "rollback": payload})
    assert result.status == HarnessStatus.FAILED
    assert result.final_phase == LoopPhase.FAILED
    assert calls[-1] == "rollback"
    assert result.events[-1].status != HarnessStatus.VERIFIED


def test_explicit_success_remains_compatible() -> None:
    result, calls = run_case(
        {"measure": {"ok": True, "status": "VERIFIED", "evidence": {"count": 1}}}
    )
    assert result.status == HarnessStatus.VERIFIED
    assert result.final_phase == LoopPhase.ACCEPT
    assert "rollback" not in calls
    assert next(e for e in result.events if e.phase == LoopPhase.MEASURE).evidence == {"count": 1}
