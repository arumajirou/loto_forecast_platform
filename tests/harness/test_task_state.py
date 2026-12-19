"""OPC-05 SDD/TDD task-state integration tests (TDD, written first)."""

from __future__ import annotations

import pytest

from loto.harness.context.task_state import (
    EvidenceKind,
    TaskState,
    TaskStateError,
    TaskStateTracker,
    TestEvidence,
    TestMapping,
)

TASK = "task-1"


def ev(command: str, exit_code: int, kind: EvidenceKind) -> TestEvidence:
    return TestEvidence(kind=kind, command=command, exit_code=exit_code, output_ref="log.txt")


def mapping(req: str, test: str | None = "tests/test_a.py::test_x") -> TestMapping:
    if test is None:
        return TestMapping(requirement_id=req, manual_check_justification="UI-only check")
    return TestMapping(requirement_id=req, test_ref=test)


def specify(tracker: TaskStateTracker) -> None:
    tracker.specify(requirement_ids=["REQ-1", "REQ-2"], acceptance_criteria=["AC-1"])


def make_ready(tracker: TaskStateTracker) -> None:
    specify(tracker)
    tracker.ready(mappings=[mapping("REQ-1"), mapping("REQ-2")])


def test_happy_path_full_lifecycle() -> None:
    tracker = TaskStateTracker(TASK)
    assert tracker.state is TaskState.PROPOSED
    make_ready(tracker)
    assert tracker.state is TaskState.READY
    tracker.record_baseline(ev("pytest tests -q", 0, EvidenceKind.BASELINE))
    tracker.begin_implementation()
    assert tracker.state is TaskState.IMPLEMENTING
    tracker.record_red(ev("pytest tests/harness/test_a.py -q", 1, EvidenceKind.RED))
    tracker.record_green(ev("pytest tests/harness -q", 0, EvidenceKind.GREEN))
    assert tracker.state is TaskState.TESTING
    tracker.to_review()
    assert tracker.state is TaskState.REVIEW_PENDING
    tracker.claim_completion()
    assert tracker.state is TaskState.ACCEPTED


def test_missing_test_mapping_blocks_ready() -> None:
    tracker = TaskStateTracker(TASK)
    specify(tracker)
    with pytest.raises(TaskStateError) as exc:
        tracker.ready(mappings=[mapping("REQ-1")])  # REQ-2 unmapped
    assert "UNMAPPED_REQUIREMENT" in str(exc.value)
    assert tracker.state is TaskState.SPECIFIED


def test_manual_check_requires_justification() -> None:
    tracker = TaskStateTracker(TASK)
    specify(tracker)
    with pytest.raises(TaskStateError):
        TestMapping(requirement_id="REQ-1", test_ref=None, manual_check_justification=None)
    # valid manual check with justification is fine
    tracker.ready(
        mappings=[mapping("REQ-1", test=None), TestMapping(requirement_id="REQ-2", test_ref="t")]
    )
    assert tracker.state is TaskState.READY


def test_false_green_rejected() -> None:
    tracker = TaskStateTracker(TASK)
    make_ready(tracker)
    tracker.record_baseline(ev("pytest tests -q", 0, EvidenceKind.BASELINE))
    tracker.begin_implementation()
    tracker.record_red(ev("pytest t -q", 1, EvidenceKind.RED))
    with pytest.raises(TaskStateError) as exc:
        tracker.record_green(ev("pytest tests -q", 1, EvidenceKind.GREEN))
    assert "FALSE_GREEN" in str(exc.value)
    assert tracker.state is TaskState.IMPLEMENTING


def test_stale_green_rejected_after_new_change() -> None:
    tracker = TaskStateTracker(TASK)
    make_ready(tracker)
    tracker.record_baseline(ev("pytest tests -q", 0, EvidenceKind.BASELINE))
    tracker.begin_implementation()
    tracker.record_red(ev("pytest t -q", 1, EvidenceKind.RED))
    tracker.record_green(ev("pytest tests -q", 0, EvidenceKind.GREEN))
    tracker.note_change()  # new edit invalidates the green evidence
    with pytest.raises(TaskStateError) as exc:
        tracker.to_review()
    assert "STALE_EVIDENCE" in str(exc.value)
    # a fresh green restores eligibility
    tracker.record_green(ev("pytest tests -q", 0, EvidenceKind.GREEN))
    tracker.to_review()
    assert tracker.state is TaskState.REVIEW_PENDING


def test_failed_baseline_blocks() -> None:
    tracker = TaskStateTracker(TASK)
    make_ready(tracker)
    tracker.record_baseline(ev("pytest tests -q", 1, EvidenceKind.BASELINE))
    assert tracker.state is TaskState.BLOCKED
    with pytest.raises(TaskStateError):
        tracker.begin_implementation()


def test_baseline_required_before_implementation() -> None:
    tracker = TaskStateTracker(TASK)
    make_ready(tracker)
    with pytest.raises(TaskStateError) as exc:
        tracker.begin_implementation()
    assert "MISSING_BASELINE" in str(exc.value)


def test_retry_exhaustion_blocks() -> None:
    tracker = TaskStateTracker(TASK, retry_budget=1)
    make_ready(tracker)
    tracker.record_baseline(ev("pytest tests -q", 0, EvidenceKind.BASELINE))
    tracker.begin_implementation()
    tracker.request_repair()
    assert tracker.state is TaskState.REPAIR_PENDING
    tracker.request_repair()  # budget exhausted -> fail closed
    assert tracker.state is TaskState.BLOCKED


def test_completion_claim_requires_evidence() -> None:
    tracker = TaskStateTracker(TASK)
    make_ready(tracker)
    tracker.record_baseline(ev("pytest tests -q", 0, EvidenceKind.BASELINE))
    tracker.begin_implementation()
    tracker.record_red(ev("pytest t -q", 1, EvidenceKind.RED))
    tracker.record_green(ev("pytest tests -q", 0, EvidenceKind.GREEN))
    # skip to_review gating by forcing state? No: to_review requires evidence, so
    # instead test direct claim from non-review state is rejected.
    with pytest.raises(TaskStateError):
        tracker.claim_completion()


def test_critical_finding_blocks_acceptance() -> None:
    tracker = TaskStateTracker(TASK)
    make_ready(tracker)
    tracker.record_baseline(ev("pytest tests -q", 0, EvidenceKind.BASELINE))
    tracker.begin_implementation()
    tracker.record_red(ev("pytest t -q", 1, EvidenceKind.RED))
    tracker.record_green(ev("pytest tests -q", 0, EvidenceKind.GREEN))
    tracker.to_review()
    tracker.add_finding(severity="critical", summary="leakage in feature pipeline")
    with pytest.raises(TaskStateError) as exc:
        tracker.claim_completion()
    assert "CRITICAL_FINDING" in str(exc.value)


def test_invalid_transition_rejected() -> None:
    tracker = TaskStateTracker(TASK)
    with pytest.raises(TaskStateError):
        tracker.claim_completion()  # PROPOSED -> ACCEPTED invalid
    with pytest.raises(TaskStateError):
        tracker.to_review()  # not in TESTING
