"""OPC-01: strict event envelope contract (OBSERVABILITY_SCHEMA.md §1-2)."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from loto.harness.adapters.opencode.envelope import (
    SCHEMA_VERSION,
    EventEnvelope,
    EventName,
    MeasurementSource,
    Phase,
    Status,
)

BASE = {
    "schema_version": SCHEMA_VERSION,
    "event_id": "evt-1",
    "timestamp_utc": "2026-12-19T04:00:00Z",
    "event_name": "opencode.tool.completed",
    "status": "PASS",
    "run_id": "run-1",
    "task_id": "task-1",
    "session_id": "ses-1",
    "measurement_source": "unavailable",
}


def _envelope(**overrides: object) -> EventEnvelope:
    return EventEnvelope.model_validate({**BASE, **overrides})


def test_minimal_envelope_roundtrips() -> None:
    env = _envelope()
    assert env.event_name is EventName.OPENCODE_TOOL_COMPLETED
    assert env.status is Status.PASS
    assert env.measurement_source is MeasurementSource.UNAVAILABLE
    assert env.retry_count == 0
    assert env.model_revision == "UNPINNED"
    assert env.attributes == {}
    assert env.evidence_refs == []


def test_extra_fields_forbidden() -> None:
    with pytest.raises(ValidationError):
        _envelope(surprise=1)


def test_unknown_event_name_rejected() -> None:
    with pytest.raises(ValidationError):
        _envelope(event_name="opencode.tool.exploded")


def test_all_design_event_names_parse() -> None:
    names = [
        "opencode.session.started",
        "opencode.session.resumed",
        "opencode.session.ended",
        "opencode.message.started",
        "opencode.message.completed",
        "opencode.tool.started",
        "opencode.tool.completed",
        "opencode.tool.failed",
        "opencode.shell.started",
        "opencode.shell.completed",
        "opencode.shell.failed",
        "opencode.permission.requested",
        "opencode.permission.granted",
        "opencode.permission.denied",
        "opencode.context.compaction.started",
        "opencode.context.compaction.completed",
        "opencode.context.compaction.failed",
        "harness.task.specified",
        "harness.task.started",
        "harness.task.blocked",
        "harness.task.completed",
        "harness.checkpoint.created",
        "harness.checkpoint.restored",
        "harness.checkpoint.rejected",
        "harness.test.started",
        "harness.test.completed",
        "harness.judge.accepted",
        "harness.judge.rejected",
        "harness.judge.repair_requested",
        "harness.rollback.started",
        "harness.rollback.completed",
        "harness.rollback.failed",
    ]
    for name in names:
        assert EventName(name) is not None


def test_status_and_phase_enums() -> None:
    env = _envelope(status="TIMEOUT", phase="TEST")
    assert env.status is Status.TIMEOUT
    assert env.phase is Phase.TEST


def test_hash_fields_must_be_sha256_hex() -> None:
    with pytest.raises(ValidationError):
        _envelope(tool_arguments_hash="not-a-hash")
    ok = "a" * 64
    env = _envelope(
        tool_arguments_hash=ok,
        tool_result_hash=ok,
        git_head_before=ok,
        git_head_after=ok,
    )
    assert env.tool_arguments_hash == ok


def test_negative_numbers_rejected() -> None:
    with pytest.raises(ValidationError):
        _envelope(duration_ms=-1)
    with pytest.raises(ValidationError):
        _envelope(retry_count=-1)
    with pytest.raises(ValidationError):
        _envelope(input_tokens=-5)


def test_schema_version_pinned() -> None:
    with pytest.raises(ValidationError):
        _envelope(schema_version="0.9")


def test_timestamp_is_utc_rfc3339() -> None:
    env = _envelope()
    assert env.timestamp_utc.tzinfo is not None
    with pytest.raises(ValidationError):
        _envelope(timestamp_utc="yesterday")
