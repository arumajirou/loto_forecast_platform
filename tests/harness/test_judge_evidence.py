from __future__ import annotations

import asyncio
import hashlib
import json
from dataclasses import fields, replace

import pytest

from loto.harness.contracts import HarnessStatus, LoopLimits, LoopPhase, LoopTask
from loto.harness.loop.budget import SessionBudget
from loto.harness.loop.controller import EngineeringLoop, LoopCallbacks
from loto.harness.loop.judge_evidence import EvidencePolicy, bind_evidence_gate

POLICY = EvidencePolicy(
    run_id="fixture-run",
    task_id="fixture-task",
    base="a" * 40,
    head="b" * 40,
    implementer="builder",
    judge="reviewer",
    test_checks=("pytest",),
    measure_checks=("metrics",),
    judge_checks=("review",),
    rollback_checks=("restored",),
)
PHASES = ("local_test", "measure", "judge", "rollback")


def run_case(
    *,
    changes=None,
    missing=None,
    corrupt=None,
    bare=None,
    tamper=False,
    timeout=False,
    rollback_failed=False,
    strict=True,
    wrong_hash=None,
    duplicate=None,
):
    records = {}
    calls = []
    changes = changes or {}

    def callback(phase):
        async def inner(task, iteration):
            calls.append(phase)
            if not strict or phase not in PHASES or phase == bare:
                return {"ok": True}
            if phase == "judge" and timeout:
                raise TimeoutError("fixture")
            if phase == "rollback" and rollback_failed:
                return {"ok": False}
            if phase == "judge" and tamper:
                records[("measure", iteration)] += b" "
            inputs = {}
            for key in {"measure": ("local_test",), "judge": ("local_test", "measure")}.get(
                phase, ()
            ):
                inputs[key] = hashlib.sha256(records[(key, iteration)]).hexdigest()
            document = {
                "run_id": POLICY.run_id,
                "task_id": POLICY.task_id,
                "head": POLICY.base if phase == "rollback" else POLICY.head,
                "iteration": iteration,
                "phase": phase,
                "actor": POLICY.judge if phase == "judge" else POLICY.implementer,
                "status": "VERIFIED",
                "exit_code": 0,
                "timed_out": False,
                "checks": dict.fromkeys(POLICY.required(phase), "PASS"),
                "inputs": inputs,
            }
            document.update(changes.get(phase, {}))
            blob = json.dumps(document, sort_keys=True).encode()
            if corrupt == phase:
                blob += b"invalid"
            if duplicate == phase:
                blob = b'{"status":"FAILED",' + blob[1:]
            records[(phase, iteration)] = blob
            if missing == phase:
                del records[(phase, iteration)]
            return {
                "ok": True,
                "status": "VERIFIED",
                "evidence": {
                    "sha256": (
                        "0" * 64 if wrong_hash == phase else hashlib.sha256(blob).hexdigest()
                    )
                },
            }

        return inner

    async def reader(phase, iteration):
        return records[(phase, iteration)]

    callbacks = LoopCallbacks(**{f.name: callback(f.name) for f in fields(LoopCallbacks)})
    task = LoopTask(
        task_id=POLICY.task_id,
        objective="fixture",
        repository="fixture",
        worktree="fixture",
        limits=LoopLimits(max_iterations=1),
    )
    loop = (
        EngineeringLoop.with_evidence(callbacks, policy=POLICY, reader=reader)
        if strict
        else EngineeringLoop(callbacks)
    )
    result = asyncio.run(loop.run(task))
    return result, calls


def test_original_accepts_bare_evidence():
    result, _ = run_case(bare="measure", strict=False)
    assert result.final_phase == LoopPhase.ACCEPT
    assert next(e for e in result.events if e.phase == LoopPhase.MEASURE).evidence == {}


def test_valid_bound_evidence_accepts():
    result, calls = run_case()
    assert result.final_phase == LoopPhase.ACCEPT
    assert result.status == HarnessStatus.VERIFIED
    assert "rollback" not in calls


@pytest.mark.parametrize("phase", ["local_test", "measure", "judge"])
@pytest.mark.parametrize("mode", ["missing", "bare", "corrupt", "wrong_hash", "duplicate"])
def test_missing_or_malformed_never_accepts(phase, mode):
    result, calls = run_case(**{mode: phase})
    assert result.status == HarnessStatus.FAILED
    assert result.final_phase == LoopPhase.ROLLBACK
    assert calls[-1] == "rollback"
    assert all(e.phase != LoopPhase.ACCEPT for e in result.events)


@pytest.mark.parametrize(
    "field,value",
    [
        ("run_id", "other"),
        ("task_id", "other"),
        ("head", "c" * 40),
        ("iteration", 2),
        ("iteration", True),
        ("phase", "measure"),
        ("actor", "builder"),
        ("exit_code", 1),
        ("exit_code", False),
        ("timed_out", True),
        ("status", "FAILED"),
        ("checks", {}),
        ("checks", {"review": "SKIP"}),
        ("inputs", {}),
    ],
)
def test_judge_rejects_invalid_bound_evidence(field, value):
    result, _ = run_case(changes={"judge": {field: value}})
    assert result.final_phase == LoopPhase.ROLLBACK
    assert result.status == HarnessStatus.FAILED


def test_previous_artifact_mutation_rejected():
    result, _ = run_case(tamper=True)
    assert result.final_phase == LoopPhase.ROLLBACK


def test_judge_timeout_rejected():
    result, _ = run_case(timeout=True)
    assert result.final_phase == LoopPhase.ROLLBACK


def test_rollback_failure_not_accepted():
    result, _ = run_case(missing="measure", rollback_failed=True)
    assert result.final_phase == LoopPhase.FAILED


def test_same_actor_policy_rejected():
    with pytest.raises(ValueError):
        replace(POLICY, judge=POLICY.implementer)


def test_binding_cannot_be_replayed():
    calls = []

    async def callback(task, iteration):
        calls.append(iteration)
        return {"ok": True}

    async def reader(phase, iteration):
        raise AssertionError("no artifact should be read")

    callbacks = LoopCallbacks(**{f.name: callback for f in fields(LoopCallbacks)})
    task = LoopTask(
        task_id=POLICY.task_id,
        objective="fixture",
        repository="fixture",
        worktree="fixture",
        limits=LoopLimits(max_iterations=1),
    )
    loop = EngineeringLoop(bind_evidence_gate(callbacks, POLICY, reader))
    asyncio.run(loop.run(task))
    before = len(calls)
    second = asyncio.run(loop.run(task))
    assert second.final_phase == LoopPhase.FAILED
    assert len(calls) == before


def test_wrong_rollback_head_not_certified():
    result, _ = run_case(missing="measure", changes={"rollback": {"head": POLICY.head}})
    assert result.final_phase == LoopPhase.FAILED


def test_strict_constructor_requires_policy_and_reader():
    async def callback(task, iteration):
        pytest.fail("must reject before any callback")

    callbacks = LoopCallbacks(**{f.name: callback for f in fields(LoopCallbacks)})
    with pytest.raises(ValueError, match="policy and reader"):
        EngineeringLoop.with_evidence(callbacks, policy=None, reader=callback)
    with pytest.raises(ValueError, match="policy and reader"):
        EngineeringLoop.with_evidence(callbacks, policy=POLICY, reader=None)


def test_strict_constructor_preserves_shared_budget():
    async def callback(task, iteration):
        return {"ok": True}

    callbacks = LoopCallbacks(**{f.name: callback for f in fields(LoopCallbacks)})
    budget = SessionBudget()
    loop = EngineeringLoop.with_evidence(callbacks, policy=POLICY, reader=callback, budget=budget)
    assert loop.budget is budget
    assert loop.callbacks is not callbacks
