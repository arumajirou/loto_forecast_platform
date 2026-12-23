"""OPC-05 SDD/TDD task-state machine with mandatory evidence gates.

Task states follow DETAILED_DESIGN §8:
``PROPOSED → SPECIFIED → READY → IMPLEMENTING → TESTING → REVIEW_PENDING →
ACCEPTED`` with failure branches ``BLOCKED``, ``FAILED``, ``REPAIR_PENDING``,
``ROLLED_BACK``. Completion claims require baseline, RED and fresh GREEN
evidence plus full requirement-to-test traceability; retry budgets reuse the
existing :class:`SessionBudget` and fail closed when exhausted.
"""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ..errors import HarnessError
from ..loop.budget import SessionBudget

Severity = Literal["low", "medium", "high", "critical"]


class TaskStateError(HarnessError):
    """Raised on an invalid state transition or missing mandatory evidence."""


class TaskState(StrEnum):
    PROPOSED = "PROPOSED"
    SPECIFIED = "SPECIFIED"
    READY = "READY"
    IMPLEMENTING = "IMPLEMENTING"
    TESTING = "TESTING"
    REVIEW_PENDING = "REVIEW_PENDING"
    ACCEPTED = "ACCEPTED"
    BLOCKED = "BLOCKED"
    FAILED = "FAILED"
    REPAIR_PENDING = "REPAIR_PENDING"
    ROLLED_BACK = "ROLLED_BACK"


_ALLOWED: dict[TaskState, set[TaskState]] = {
    TaskState.PROPOSED: {TaskState.SPECIFIED, TaskState.BLOCKED, TaskState.FAILED},
    TaskState.SPECIFIED: {TaskState.READY, TaskState.BLOCKED, TaskState.FAILED},
    TaskState.READY: {TaskState.IMPLEMENTING, TaskState.BLOCKED, TaskState.FAILED},
    TaskState.IMPLEMENTING: {
        TaskState.TESTING,
        TaskState.REPAIR_PENDING,
        TaskState.BLOCKED,
        TaskState.FAILED,
        TaskState.ROLLED_BACK,
    },
    TaskState.TESTING: {
        TaskState.REVIEW_PENDING,
        TaskState.REPAIR_PENDING,
        TaskState.BLOCKED,
        TaskState.FAILED,
        TaskState.ROLLED_BACK,
    },
    TaskState.REPAIR_PENDING: {TaskState.IMPLEMENTING, TaskState.BLOCKED, TaskState.FAILED},
    TaskState.REVIEW_PENDING: {
        TaskState.ACCEPTED,
        TaskState.REPAIR_PENDING,
        TaskState.BLOCKED,
        TaskState.FAILED,
        TaskState.ROLLED_BACK,
    },
    TaskState.BLOCKED: {TaskState.REPAIR_PENDING, TaskState.FAILED},
    TaskState.ACCEPTED: set(),
    TaskState.FAILED: set(),
    TaskState.ROLLED_BACK: set(),
}


class EvidenceKind(StrEnum):
    BASELINE = "baseline"
    RED = "red"
    GREEN = "green"
    REGRESSION = "regression"


class TestEvidence(BaseModel):
    model_config = ConfigDict(extra="forbid")

    __test__ = False  # prevent pytest collection of this model class

    kind: EvidenceKind
    command: str = Field(min_length=1)
    exit_code: int
    output_ref: str = Field(min_length=1)
    recorded_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class TestMapping(BaseModel):
    model_config = ConfigDict(extra="forbid")

    __test__ = False  # prevent pytest collection of this model class

    requirement_id: str = Field(min_length=1)
    test_ref: str | None = None
    manual_check_justification: str | None = None

    @model_validator(mode="after")
    def _require_one_coverage(self) -> TestMapping:
        if bool(self.test_ref) == bool(self.manual_check_justification):
            raise TaskStateError(
                "TEST_MAPPING_INVALID: exactly one of test_ref or "
                "manual_check_justification is required"
            )
        return self


class Finding(BaseModel):
    model_config = ConfigDict(extra="forbid")

    severity: Severity
    summary: str = Field(min_length=1)
    recorded_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class TaskStateTracker:
    """SDD/TDD task lifecycle with fail-closed evidence gates."""

    def __init__(self, task_id: str, retry_budget: int = 5) -> None:
        if not task_id.strip():
            raise ValueError("empty task ID")
        if not 1 <= retry_budget <= 5:
            raise ValueError("retry_budget must be within policy bounds (1..5)")
        self.task_id = task_id
        self._state = TaskState.PROPOSED
        self._budget = SessionBudget(max_task_repairs=retry_budget)
        self._requirement_ids: list[str] = []
        self._acceptance_criteria: list[str] = []
        self._mappings: dict[str, TestMapping] = {}
        self._baseline: TestEvidence | None = None
        self._red: TestEvidence | None = None
        self._green: TestEvidence | None = None
        self._green_stale = False
        self._findings: list[Finding] = []

    @property
    def state(self) -> TaskState:
        return self._state

    def _transition(self, target: TaskState) -> None:
        if target not in _ALLOWED[self._state]:
            raise TaskStateError(f"INVALID_TRANSITION: {self._state} -> {target}")
        self._state = target

    def specify(self, requirement_ids: list[str], acceptance_criteria: list[str]) -> None:
        if not requirement_ids or not acceptance_criteria:
            raise TaskStateError(
                "SPECIFICATION_INCOMPLETE: requirements and acceptance criteria required"
            )
        self._transition(TaskState.SPECIFIED)
        self._requirement_ids = list(requirement_ids)
        self._acceptance_criteria = list(acceptance_criteria)

    def ready(self, mappings: list[TestMapping]) -> None:
        covered = {mapping.requirement_id for mapping in mappings}
        missing = [req for req in self._requirement_ids if req not in covered]
        if missing:
            raise TaskStateError(f"UNMAPPED_REQUIREMENT: {missing}")
        self._transition(TaskState.READY)
        self._mappings = {mapping.requirement_id: mapping for mapping in mappings}

    def record_baseline(self, evidence: TestEvidence) -> None:
        if evidence.kind is not EvidenceKind.BASELINE:
            raise TaskStateError("INVALID_EVIDENCE_KIND: expected baseline")
        self._baseline = evidence
        if evidence.exit_code != 0:
            self._state = TaskState.BLOCKED

    def begin_implementation(self) -> None:
        if self._state is TaskState.REPAIR_PENDING:
            self._state = TaskState.IMPLEMENTING
            return
        if self._baseline is None or self._baseline.exit_code != 0:
            raise TaskStateError("MISSING_BASELINE: baseline tests must pass before modification")
        self._transition(TaskState.IMPLEMENTING)

    def record_red(self, evidence: TestEvidence) -> None:
        if evidence.kind is not EvidenceKind.RED:
            raise TaskStateError("INVALID_EVIDENCE_KIND: expected red")
        if evidence.exit_code == 0:
            raise TaskStateError("RED_MUST_FAIL: TDD red evidence requires a failing test")
        if self._state is not TaskState.IMPLEMENTING:
            raise TaskStateError(f"INVALID_TRANSITION: {self._state} -> red recording")
        self._red = evidence

    def record_green(self, evidence: TestEvidence) -> None:
        if evidence.kind is not EvidenceKind.GREEN:
            raise TaskStateError("INVALID_EVIDENCE_KIND: expected green")
        if evidence.exit_code != 0:
            raise TaskStateError("FALSE_GREEN: green evidence requires exit code 0")
        if self._state not in (TaskState.IMPLEMENTING, TaskState.TESTING):
            raise TaskStateError(f"INVALID_TRANSITION: {self._state} -> green recording")
        self._green = evidence
        self._green_stale = False
        if self._state is TaskState.IMPLEMENTING:
            self._transition(TaskState.TESTING)

    def note_change(self) -> None:
        if self._state not in (
            TaskState.IMPLEMENTING,
            TaskState.TESTING,
            TaskState.REPAIR_PENDING,
        ):
            raise TaskStateError(f"INVALID_TRANSITION: {self._state} -> note_change")
        if self._green is not None:
            self._green_stale = True

    def request_repair(self) -> None:
        if self._state not in (
            TaskState.IMPLEMENTING,
            TaskState.TESTING,
            TaskState.REVIEW_PENDING,
            TaskState.REPAIR_PENDING,
        ):
            raise TaskStateError(f"INVALID_TRANSITION: {self._state} -> request_repair")
        if not self._budget.reserve("repair", self.task_id):
            self._state = TaskState.BLOCKED
            return
        self._state = TaskState.REPAIR_PENDING

    def add_finding(self, severity: Severity, summary: str) -> None:
        self._findings.append(Finding(severity=severity, summary=summary))

    def to_review(self) -> None:
        if self._state is not TaskState.TESTING:
            raise TaskStateError(f"INVALID_TRANSITION: {self._state} -> REVIEW_PENDING")
        if self._red is None:
            raise TaskStateError("MISSING_RED_EVIDENCE")
        if self._green is None or self._green_stale:
            raise TaskStateError("STALE_EVIDENCE: green evidence predates the latest change")
        self._transition(TaskState.REVIEW_PENDING)

    def claim_completion(self) -> None:
        if self._state is not TaskState.REVIEW_PENDING:
            raise TaskStateError(f"INVALID_TRANSITION: {self._state} -> ACCEPTED")
        if self._baseline is None:
            raise TaskStateError("INSUFFICIENT_EVIDENCE: missing baseline")
        if self._red is None or self._green is None or self._green_stale:
            raise TaskStateError("INSUFFICIENT_EVIDENCE: missing red/green evidence")
        if any(finding.severity == "critical" for finding in self._findings):
            raise TaskStateError("CRITICAL_FINDING: acceptance blocked by critical finding")
        self._transition(TaskState.ACCEPTED)
