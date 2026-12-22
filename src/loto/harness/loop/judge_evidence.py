"""Strict evidence adapter for existing EngineeringLoop callbacks.

The caller must provide a trusted, read-only evidence transport and independently
assigned actor identities. This module checks content and identity, not OS-level
isolation, actor authentication, or the formal 48-item acceptance policy.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from typing import Any

from ..contracts import HarnessStatus, LoopTask
from .controller import LoopCallbacks, PhaseCallback

EvidenceReader = Callable[[str, int], Awaitable[bytes]]
_PHASES = ("local_test", "measure", "judge", "rollback")
_FIELDS = {
    "run_id",
    "task_id",
    "head",
    "iteration",
    "phase",
    "actor",
    "status",
    "exit_code",
    "timed_out",
    "checks",
    "inputs",
}


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _strict_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate evidence key")
        result[key] = value
    return result


@dataclass(frozen=True)
class EvidencePolicy:
    run_id: str
    task_id: str
    base: str
    head: str
    implementer: str
    judge: str
    test_checks: tuple[str, ...]
    measure_checks: tuple[str, ...]
    judge_checks: tuple[str, ...]
    rollback_checks: tuple[str, ...]

    def __post_init__(self) -> None:
        for value in (self.run_id, self.task_id, self.implementer, self.judge):
            if not isinstance(value, str) or not value.strip():
                raise ValueError("empty evidence identity")
        if self.implementer == self.judge:
            raise ValueError("judge identity must differ from implementer")
        if any(not re.fullmatch(r"[0-9a-f]{40}", value) for value in (self.base, self.head)):
            raise ValueError("fixed Git revisions required")
        for names in (
            self.test_checks,
            self.measure_checks,
            self.judge_checks,
            self.rollback_checks,
        ):
            if (
                not isinstance(names, tuple)
                or not names
                or any(not isinstance(name, str) or not name.strip() for name in names)
                or len(set(names)) != len(names)
            ):
                raise ValueError("nonempty unique required checks expected")

    def required(self, phase: str) -> tuple[str, ...]:
        return {
            "local_test": self.test_checks,
            "measure": self.measure_checks,
            "judge": self.judge_checks,
            "rollback": self.rollback_checks,
        }[phase]


def _validate_phase_result(raw: Any, task: LoopTask, policy: EvidencePolicy) -> None:
    if (
        task.task_id != policy.task_id
        or not isinstance(raw, dict)
        or raw.get("ok") is not True
        or raw.get("status") != HarnessStatus.VERIFIED
    ):
        raise ValueError("phase not explicitly verified")


def _extract_claimed_digest(raw: Any) -> str:
    evidence = raw.get("evidence")
    if not isinstance(evidence, dict) or set(evidence) != {"sha256"}:
        raise ValueError("missing evidence digest")
    claimed = evidence["sha256"]
    if not isinstance(claimed, str) or not re.fullmatch(r"[0-9a-f]{64}", claimed):
        raise ValueError("invalid evidence digest")
    return claimed


async def _read_evidence_blob(reader: EvidenceReader, phase: str, iteration: int) -> bytes:
    blob = await reader(phase, iteration)
    if type(blob) is not bytes or not blob or len(blob) > 1024 * 1024:
        raise ValueError("invalid evidence bytes")
    return blob


def _parse_evidence_document(blob: bytes) -> dict[str, Any]:
    document = json.loads(blob, object_pairs_hook=_strict_object)
    if not isinstance(document, dict) or set(document) != _FIELDS:
        raise ValueError("invalid evidence schema")
    return document


def _expected_head_and_actor(policy: EvidencePolicy, phase: str) -> tuple[str, str]:
    return (
        policy.base if phase == "rollback" else policy.head,
        policy.judge if phase == "judge" else policy.implementer,
    )


def _validate_evidence_identity(
    document: dict[str, Any],
    policy: EvidencePolicy,
    phase: str,
    iteration: int,
    expected: tuple[str, str],
) -> None:
    expected_head, expected_actor = expected
    if (
        document["run_id"] != policy.run_id
        or document["task_id"] != policy.task_id
        or document["head"] != expected_head
        or document["phase"] != phase
        or document["actor"] != expected_actor
        or type(document["iteration"]) is not int
        or document["iteration"] != iteration
    ):
        raise ValueError("evidence identity mismatch")


def _validate_evidence_execution(document: dict[str, Any]) -> None:
    if (
        document["status"] != "VERIFIED"
        or type(document["exit_code"]) is not int
        or document["exit_code"] != 0
        or document["timed_out"] is not False
    ):
        raise ValueError("evidence indicates unsuccessful execution")


def _validate_evidence_checks(document: dict[str, Any], policy: EvidencePolicy, phase: str) -> None:
    checks = document["checks"]
    if (
        not isinstance(checks, dict)
        or set(checks) != set(policy.required(phase))
        or any(value != "PASS" for value in checks.values())
    ):
        raise ValueError("required checks did not pass")


async def _verify_prior_inputs(
    phase: str,
    iteration: int,
    verified: dict[tuple[str, int], str],
    reader: EvidenceReader,
) -> dict[str, str]:
    inputs: dict[str, str] = {}
    if phase == "measure":
        inputs["local_test"] = verified[("local_test", iteration)]
    elif phase == "judge":
        for previous in ("local_test", "measure"):
            inputs[previous] = verified[(previous, iteration)]
            current = await reader(previous, iteration)
            if type(current) is not bytes or _digest(current) != inputs[previous]:
                raise ValueError("previous evidence changed")
    return inputs


def _verified_result(
    policy: EvidencePolicy,
    phase: str,
    iteration: int,
    claimed: str,
    expected_head: str,
) -> dict:
    return {
        "ok": True,
        "status": HarnessStatus.VERIFIED,
        "summary": f"{phase} evidence verified",
        "evidence": {
            "sha256": claimed,
            "run_id": policy.run_id,
            "head": expected_head,
            "iteration": iteration,
        },
    }


def bind_evidence_gate(
    callbacks: LoopCallbacks,
    policy: EvidencePolicy,
    reader: EvidenceReader,
) -> LoopCallbacks:
    """Bind evidence to one run/task and fixed candidate SHA; use a new binding per run.

    Existing timeouts, cancellation, repair budgets and rollback transitions
    remain controlled by EngineeringLoop. An unsuccessful gate returns FAILED.
    """
    verified: dict[tuple[str, int], str] = {}
    started = False

    async def observe_once(task: LoopTask, iteration: int) -> dict:
        nonlocal started
        if started or task.task_id != policy.task_id or iteration != 0:
            return {
                "ok": False,
                "status": HarnessStatus.FAILED,
                "summary": "evidence binding already used or wrong task",
            }
        started = True
        return await callbacks.observe(task, iteration)

    async def checked(phase: str, task: LoopTask, iteration: int, raw: Any) -> dict:
        _validate_phase_result(raw, task, policy)
        claimed = _extract_claimed_digest(raw)
        blob = await _read_evidence_blob(reader, phase, iteration)
        if _digest(blob) != claimed:
            raise ValueError("evidence hash mismatch")
        document = _parse_evidence_document(blob)
        expected_head, expected_actor = _expected_head_and_actor(policy, phase)
        _validate_evidence_identity(
            document, policy, phase, iteration, (expected_head, expected_actor)
        )
        _validate_evidence_execution(document)
        _validate_evidence_checks(document, policy, phase)
        inputs = await _verify_prior_inputs(phase, iteration, verified, reader)
        if document["inputs"] != inputs:
            raise ValueError("prior evidence binding mismatch")
        verified[(phase, iteration)] = claimed
        return _verified_result(policy, phase, iteration, claimed, expected_head)

    def wrap(phase: str, callback: PhaseCallback) -> PhaseCallback:
        async def wrapped(task: LoopTask, iteration: int) -> dict:
            # Never allow old evidence to survive a repeated invocation.
            verified.pop((phase, iteration), None)
            try:
                return await checked(phase, task, iteration, await callback(task, iteration))
            except TimeoutError:
                # Preserve the controller's deadline/timeout failure semantics.
                raise
            except Exception as exc:
                # Keep private artifact content and provider errors out of public events.
                return {
                    "ok": False,
                    "status": HarnessStatus.FAILED,
                    "summary": f"{phase} evidence rejected: {type(exc).__name__}",
                    "failure_signature": f"{phase}:evidence_rejected",
                }

        return wrapped

    return replace(
        callbacks,
        observe=observe_once,
        **{phase: wrap(phase, getattr(callbacks, phase)) for phase in _PHASES},
    )
