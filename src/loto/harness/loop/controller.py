from __future__ import annotations

import asyncio
import time
from collections import Counter
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from ..contracts import (
    HarnessStatus,
    LoopEvent,
    LoopPhase,
    LoopResult,
    LoopTask,
)
from .budget import SessionBudget
from .state import LoopStateMachine

if TYPE_CHECKING:
    from .judge_evidence import EvidencePolicy, EvidenceReader

PhaseCallback = Callable[[LoopTask, int], Awaitable[dict]]


@dataclass
class LoopCallbacks:
    observe: PhaseCallback
    diagnose: PhaseCallback
    plan: PhaseCallback
    checkpoint: PhaseCallback
    change: PhaseCallback
    local_test: PhaseCallback
    measure: PhaseCallback
    review: PhaseCallback
    judge: PhaseCallback
    rollback: PhaseCallback


class EngineeringLoop:
    def __init__(self, callbacks: LoopCallbacks, *, budget: SessionBudget | None = None) -> None:
        self.callbacks = callbacks
        self.budget = budget

    @classmethod
    def with_evidence(
        cls,
        callbacks: LoopCallbacks,
        *,
        policy: EvidencePolicy,
        reader: EvidenceReader,
        budget: SessionBudget | None = None,
    ) -> EngineeringLoop:
        """Construct the strict path; legacy construction is not certification.

        A trusted caller must supply authenticated actor identities and a
        read-only evidence reader. A new binding is required for a new run.
        """
        from .judge_evidence import EvidencePolicy, bind_evidence_gate

        if not isinstance(policy, EvidencePolicy) or not callable(reader):
            raise ValueError("strict evidence policy and reader required")
        return cls(bind_evidence_gate(callbacks, policy, reader), budget=budget)

    async def run(self, task: LoopTask) -> LoopResult:
        budget = self.budget if self.budget is not None else SessionBudget()
        deadline = min(time.monotonic() + task.limits.max_wall_seconds, budget.deadline)
        rollback_timeout = 30.0
        state = LoopStateMachine()
        events: list[LoopEvent] = []
        sequence = 0
        iteration = 0
        signatures: Counter[str] = Counter()

        async def execute(phase: LoopPhase, callback: PhaseCallback) -> dict:
            nonlocal sequence
            try:
                remaining = (
                    rollback_timeout if phase == LoopPhase.ROLLBACK else deadline - time.monotonic()
                )
                if remaining <= 0:
                    raise TimeoutError("loop deadline exhausted")
                async with asyncio.timeout(remaining):
                    raw = await callback(task, iteration)
                if phase != LoopPhase.ROLLBACK and time.monotonic() >= deadline:
                    raise TimeoutError("loop deadline exhausted")
                if not isinstance(raw, dict):
                    raise ValueError("callback must return a mapping")
                payload = dict(raw)
                explicit_ok = payload.get("ok") is True
                status = HarnessStatus(
                    payload.get(
                        "status", HarnessStatus.VERIFIED if explicit_ok else HarnessStatus.FAILED
                    )
                )
                evidence = payload.get("evidence")
                if evidence is not None and not isinstance(evidence, dict):
                    raise ValueError("callback evidence must be a mapping")
                payload["ok"] = explicit_ok and status == HarnessStatus.VERIFIED
                if not payload["ok"] and status == HarnessStatus.VERIFIED:
                    status = HarnessStatus.FAILED
            except Exception as exc:
                # Exception details may contain sensitive command or provider data.
                status = HarnessStatus.FAILED
                payload = {
                    "ok": False,
                    "summary": f"{phase.value} callback failed: {type(exc).__name__}",
                    "failure_signature": f"{phase.value}:{type(exc).__name__}",
                }
            sequence += 1
            events.append(
                LoopEvent(
                    sequence=sequence,
                    phase=phase,
                    status=status,
                    summary=str(payload.get("summary", phase.value)),
                    evidence=dict(payload.get("evidence") or {}),
                )
            )
            return payload

        rollback_task: asyncio.Task[dict] | None = None

        async def rollback_once() -> dict:
            nonlocal rollback_task
            if rollback_task is None:
                state.transition(LoopPhase.ROLLBACK)
                rollback_task = asyncio.create_task(
                    execute(LoopPhase.ROLLBACK, self.callbacks.rollback)
                )
            return await asyncio.shield(rollback_task)

        async def fail_after_change(signature: str | None = None) -> LoopResult:
            rollback = await rollback_once()
            if rollback.get("ok") is not True:
                state.transition(LoopPhase.FAILED)
            return LoopResult(
                task_id=task.task_id,
                status=HarnessStatus.FAILED,
                final_phase=state.phase,
                iterations=iteration,
                events=events,
                failure_signature=signature,
            )

        for phase, callback in [
            (LoopPhase.OBSERVE, self.callbacks.observe),
            (LoopPhase.DIAGNOSE, self.callbacks.diagnose),
            (LoopPhase.PLAN, self.callbacks.plan),
            (LoopPhase.CHECKPOINT, self.callbacks.checkpoint),
        ]:
            if state.phase != phase:
                state.transition(phase)
            payload = await execute(phase, callback)
            if payload.get("ok") is not True:
                return LoopResult(
                    task_id=task.task_id,
                    status=HarnessStatus.FAILED,
                    final_phase=LoopPhase.FAILED,
                    iterations=iteration,
                    events=events,
                )
            next_phase = {
                LoopPhase.OBSERVE: LoopPhase.DIAGNOSE,
                LoopPhase.DIAGNOSE: LoopPhase.PLAN,
                LoopPhase.PLAN: LoopPhase.CHECKPOINT,
                LoopPhase.CHECKPOINT: LoopPhase.CHANGE,
            }[phase]
            state.transition(next_phase)

        try:
            while iteration < task.limits.max_iterations:
                if time.monotonic() >= deadline:
                    return await fail_after_change("wall_clock_limit")
                if iteration > 0 and not budget.reserve("repair", task.task_id):
                    return await fail_after_change("repair_budget_exhausted")
                iteration += 1
                change = await execute(LoopPhase.CHANGE, self.callbacks.change)
                if change.get("ok") is not True:
                    return await fail_after_change(
                        str(change.get("failure_signature") or "") or None
                    )

                state.transition(LoopPhase.LOCAL_TEST)
                test = await execute(LoopPhase.LOCAL_TEST, self.callbacks.local_test)
                if (
                    time.monotonic() >= deadline
                    or test.get("failure_signature") == "LOCAL_TEST:TimeoutError"
                ):
                    return await fail_after_change("wall_clock_limit")
                signature = str(test.get("failure_signature") or "")
                if test.get("ok", False) is not True:
                    if signature:
                        signatures[signature] += 1
                    if signature and signatures[signature] >= task.limits.max_same_failure_repeats:
                        return await fail_after_change(signature)
                    state.transition(LoopPhase.REPAIR)
                    sequence += 1
                    events.append(
                        LoopEvent(
                            sequence=sequence,
                            phase=LoopPhase.REPAIR,
                            status=HarnessStatus.PENDING,
                            summary="repair requested after failed local test",
                            evidence={"failure_signature": signature},
                        )
                    )
                    state.transition(LoopPhase.CHANGE)
                    continue

                state.transition(LoopPhase.MEASURE)
                measure = await execute(LoopPhase.MEASURE, self.callbacks.measure)
                if measure.get("ok") is not True:
                    return await fail_after_change(
                        str(measure.get("failure_signature") or "") or None
                    )
                state.transition(LoopPhase.REVIEW)
                review = await execute(LoopPhase.REVIEW, self.callbacks.review)
                if (
                    time.monotonic() >= deadline
                    or review.get("failure_signature") == "REVIEW:TimeoutError"
                ):
                    return await fail_after_change("wall_clock_limit")
                if review.get("ok", False) is not True:
                    signature = str(review.get("failure_signature") or "")
                    if signature:
                        signatures[signature] += 1
                        if signatures[signature] >= task.limits.max_same_failure_repeats:
                            return await fail_after_change(signature)
                    state.transition(LoopPhase.REPAIR)
                    sequence += 1
                    events.append(
                        LoopEvent(
                            sequence=sequence,
                            phase=LoopPhase.REPAIR,
                            status=HarnessStatus.PENDING,
                            summary="repair requested by reviewer",
                        )
                    )
                    state.transition(LoopPhase.CHANGE)
                    continue

                state.transition(LoopPhase.JUDGE)
                judge = await execute(LoopPhase.JUDGE, self.callbacks.judge)
                if (
                    time.monotonic() >= deadline
                    or judge.get("failure_signature") == "JUDGE:TimeoutError"
                ):
                    return await fail_after_change("wall_clock_limit")
                if judge.get("ok", False) is True:
                    state.transition(LoopPhase.ACCEPT)
                    sequence += 1
                    events.append(
                        LoopEvent(
                            sequence=sequence,
                            phase=LoopPhase.ACCEPT,
                            status=HarnessStatus.VERIFIED,
                            summary="all acceptance gates passed",
                        )
                    )
                    return LoopResult(
                        task_id=task.task_id,
                        status=HarnessStatus.VERIFIED,
                        final_phase=LoopPhase.ACCEPT,
                        iterations=iteration,
                        events=events,
                    )
                signature = str(judge.get("failure_signature") or "")
                if signature:
                    signatures[signature] += 1
                    if signatures[signature] >= task.limits.max_same_failure_repeats:
                        return await fail_after_change(signature)
                state.transition(LoopPhase.REPAIR)
                sequence += 1
                events.append(
                    LoopEvent(
                        sequence=sequence,
                        phase=LoopPhase.REPAIR,
                        status=HarnessStatus.PENDING,
                        summary="repair requested by judge",
                    )
                )
                state.transition(LoopPhase.CHANGE)

            return await fail_after_change()

        except asyncio.CancelledError as cancelled:
            # Once a mutation has started, cancellation must not leave the
            # worktree unrolled back. Reuse an already running rollback.
            if iteration > 0:
                cleanup = asyncio.create_task(rollback_once())
                while not cleanup.done():
                    try:
                        await asyncio.shield(cleanup)
                    except asyncio.CancelledError:
                        continue
                rollback = cleanup.result()
                if rollback.get("ok") is not True:
                    if state.phase == LoopPhase.ROLLBACK:
                        state.transition(LoopPhase.FAILED)
                    raise RuntimeError("rollback failed during cancellation") from cancelled
            raise
