"""Strict event envelope — OBSERVABILITY_SCHEMA.md §1-2, schema_version 1.0."""

from __future__ import annotations

import re
from datetime import datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

SCHEMA_VERSION = "1.0"

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


class Status(StrEnum):
    PASS = "PASS"
    FAIL = "FAIL"
    TIMEOUT = "TIMEOUT"
    CANCELLED = "CANCELLED"
    DEGRADED = "DEGRADED"


class Phase(StrEnum):
    PLAN = "PLAN"
    IMPLEMENT = "IMPLEMENT"
    TEST = "TEST"
    REVIEW = "REVIEW"
    RECOVER = "RECOVER"


class MeasurementSource(StrEnum):
    PROVIDER = "provider"
    GATEWAY = "gateway"
    ESTIMATED = "estimated"
    UNAVAILABLE = "unavailable"


class EventName(StrEnum):
    OPENCODE_SESSION_STARTED = "opencode.session.started"
    OPENCODE_SESSION_RESUMED = "opencode.session.resumed"
    OPENCODE_SESSION_ENDED = "opencode.session.ended"
    OPENCODE_MESSAGE_STARTED = "opencode.message.started"
    OPENCODE_MESSAGE_COMPLETED = "opencode.message.completed"
    OPENCODE_TOOL_STARTED = "opencode.tool.started"
    OPENCODE_TOOL_COMPLETED = "opencode.tool.completed"
    OPENCODE_TOOL_FAILED = "opencode.tool.failed"
    OPENCODE_SHELL_STARTED = "opencode.shell.started"
    OPENCODE_SHELL_COMPLETED = "opencode.shell.completed"
    OPENCODE_SHELL_FAILED = "opencode.shell.failed"
    OPENCODE_PERMISSION_REQUESTED = "opencode.permission.requested"
    OPENCODE_PERMISSION_GRANTED = "opencode.permission.granted"
    OPENCODE_PERMISSION_DENIED = "opencode.permission.denied"
    OPENCODE_CONTEXT_COMPACTION_STARTED = "opencode.context.compaction.started"
    OPENCODE_CONTEXT_COMPACTION_COMPLETED = "opencode.context.compaction.completed"
    OPENCODE_CONTEXT_COMPACTION_FAILED = "opencode.context.compaction.failed"
    HARNESS_TASK_SPECIFIED = "harness.task.specified"
    HARNESS_TASK_STARTED = "harness.task.started"
    HARNESS_TASK_BLOCKED = "harness.task.blocked"
    HARNESS_TASK_COMPLETED = "harness.task.completed"
    HARNESS_CHECKPOINT_CREATED = "harness.checkpoint.created"
    HARNESS_CHECKPOINT_RESTORED = "harness.checkpoint.restored"
    HARNESS_CHECKPOINT_REJECTED = "harness.checkpoint.rejected"
    HARNESS_TEST_STARTED = "harness.test.started"
    HARNESS_TEST_COMPLETED = "harness.test.completed"
    HARNESS_JUDGE_ACCEPTED = "harness.judge.accepted"
    HARNESS_JUDGE_REJECTED = "harness.judge.rejected"
    HARNESS_JUDGE_REPAIR_REQUESTED = "harness.judge.repair_requested"
    HARNESS_ROLLBACK_STARTED = "harness.rollback.started"
    HARNESS_ROLLBACK_COMPLETED = "harness.rollback.completed"
    HARNESS_ROLLBACK_FAILED = "harness.rollback.failed"


def _sha256_or_none(value: str | None) -> str | None:
    if value is not None and not _SHA256_RE.match(value):
        raise ValueError("hash fields must be 64-char lowercase sha256 hex")
    return value


class EventEnvelope(BaseModel):
    """Strict, extra=forbid envelope; optional values stay null when unavailable."""

    model_config = ConfigDict(extra="forbid")

    schema_version: str = Field(pattern=r"^1\.0$")
    event_id: str = Field(min_length=1)
    timestamp_utc: datetime
    event_name: EventName
    status: Status
    run_id: str = Field(min_length=1)
    task_id: str = Field(min_length=1)
    session_id: str = ""
    parent_task_id: str | None = None
    agent_id: str | None = None
    model_id: str | None = None
    model_revision: str = "UNPINNED"
    trace_id: str | None = None
    span_id: str | None = None
    phase: Phase | None = None
    tool_name: str | None = None
    tool_arguments_hash: str | None = None
    tool_result_hash: str | None = None
    duration_ms: int | None = Field(default=None, ge=0)
    input_tokens: int | None = Field(default=None, ge=0)
    output_tokens: int | None = Field(default=None, ge=0)
    context_usage_tokens: int | None = Field(default=None, ge=0)
    measurement_source: MeasurementSource = MeasurementSource.UNAVAILABLE
    measurement_confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    exit_code: int | None = None
    retry_count: int = Field(default=0, ge=0)
    git_head_before: str | None = None
    git_head_after: str | None = None
    evidence_refs: list[str] = Field(default_factory=list)
    attributes: dict[str, str] = Field(default_factory=dict)

    def model_post_init(self, __context: Any) -> None:  # noqa: ANN401
        for field in (
            "tool_arguments_hash",
            "tool_result_hash",
            "git_head_before",
            "git_head_after",
        ):
            _sha256_or_none(getattr(self, field))
