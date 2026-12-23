"""OPC-02: correlation hierarchy and collision rejection (DETAILED_DESIGN.md §4)."""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from loto.harness.adapters.opencode.config import OpenCodeAdapterSettings
from loto.harness.adapters.opencode.correlation import (
    CorrelationError,
    CorrelationRegistry,
)
from loto.harness.adapters.opencode.envelope import EventEnvelope


def _envelope(**overrides: object) -> EventEnvelope:
    base: dict[str, object] = {
        "schema_version": "1.0",
        "event_id": "evt-1",
        "timestamp_utc": "2026-12-19T04:00:00Z",
        "event_name": "opencode.tool.completed",
        "status": "PASS",
        "run_id": "run-1",
        "task_id": "task-1",
        "session_id": "ses-1",
        "measurement_source": "unavailable",
    }
    base.update(overrides)
    return EventEnvelope.model_validate(base)


def _registry(tmp_path: Path) -> CorrelationRegistry:
    return CorrelationRegistry(OpenCodeAdapterSettings(evidence_root=tmp_path))


def test_valid_hierarchy_accepted(tmp_path: Path) -> None:
    registry = _registry(tmp_path)
    assert registry.register(_envelope()) == "new"
    assert registry.register(_envelope(event_id="evt-2")) == "consistent"


def test_same_task_under_two_runs_rejected(tmp_path: Path) -> None:
    registry = _registry(tmp_path)
    registry.register(_envelope())
    with pytest.raises(CorrelationError):
        registry.register(_envelope(event_id="evt-2", run_id="run-2"))


def test_same_run_two_tasks_consistent(tmp_path: Path) -> None:
    registry = _registry(tmp_path)
    registry.register(_envelope())
    assert registry.register(_envelope(event_id="evt-2", task_id="task-2")) == "consistent"


def test_event_id_reuse_with_different_payload_rejected(tmp_path: Path) -> None:
    registry = _registry(tmp_path)
    registry.register(_envelope())
    with pytest.raises(CorrelationError):
        registry.register(_envelope(task_id="task-9"))


def test_self_referencing_parent_rejected(tmp_path: Path) -> None:
    registry = _registry(tmp_path)
    with pytest.raises(CorrelationError):
        registry.register(_envelope(parent_task_id="task-1"))


def test_trace_id_must_be_32_hex(tmp_path: Path) -> None:
    registry = _registry(tmp_path)
    with pytest.raises(CorrelationError):
        registry.register(_envelope(trace_id="zzz"))


def test_session_must_not_impersonate_run(tmp_path: Path) -> None:
    registry = _registry(tmp_path)
    with pytest.raises(CorrelationError):
        registry.register(_envelope(session_id="run-1"))


def test_empty_identifiers_rejected(tmp_path: Path) -> None:
    registry = _registry(tmp_path)
    # Both layers fail closed: the strict envelope and the registry guard.
    with pytest.raises((ValidationError, CorrelationError)):
        registry.register(_envelope(task_id=""))
