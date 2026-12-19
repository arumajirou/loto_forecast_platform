"""OPC-02: normalization must never fabricate measurements (DETAILED_DESIGN.md §3,5)."""

from __future__ import annotations

from pathlib import Path

import pytest

from loto.harness.adapters.opencode.config import OpenCodeAdapterSettings
from loto.harness.adapters.opencode.envelope import EventEnvelope
from loto.harness.adapters.opencode.errors import NormalizationError
from loto.harness.adapters.opencode.normalize import normalize_event

CTX = {
    "run_id": "run-1",
    "task_id": "task-1",
    "project": "loto",
}


def _settings(tmp_path: Path) -> OpenCodeAdapterSettings:
    return OpenCodeAdapterSettings(evidence_root=tmp_path / "evidence")


def test_normalize_minimal_tool_event(tmp_path: Path) -> None:
    raw = {
        "event_name": "opencode.tool.completed",
        "status": "PASS",
        "timestamp_utc": "2026-12-19T04:00:00Z",
        "session_id": "ses-1",
        "agent_id": "build",
        "tool_name": "read",
        "duration_ms": 12,
    }
    env = normalize_event(raw, **CTX, settings=_settings(tmp_path))
    assert isinstance(env, EventEnvelope)
    assert env.run_id == "run-1"
    assert env.task_id == "task-1"
    assert env.session_id == "ses-1"
    # No fabricated measurements.
    assert env.input_tokens is None
    assert env.output_tokens is None
    assert env.context_usage_tokens is None
    assert env.exit_code is None
    assert env.measurement_source.value == "unavailable"
    assert env.event_id  # deterministic id assigned


def test_normalize_is_deterministic_without_event_id(tmp_path: Path) -> None:
    raw = {
        "event_name": "opencode.shell.completed",
        "status": "PASS",
        "timestamp_utc": "2026-12-19T04:00:01Z",
        "session_id": "ses-1",
        "exit_code": 0,
        "duration_ms": 30,
    }
    a = normalize_event(raw, **CTX, settings=_settings(tmp_path))
    b = normalize_event(raw, **CTX, settings=_settings(tmp_path))
    assert a.event_id == b.event_id


def test_normalize_explicit_event_id_preserved(tmp_path: Path) -> None:
    raw = {
        "event_id": "given-id",
        "event_name": "harness.test.completed",
        "status": "PASS",
        "timestamp_utc": "2026-12-19T04:00:02Z",
        "exit_code": 0,
    }
    env = normalize_event(raw, **CTX, settings=_settings(tmp_path))
    assert env.event_id == "given-id"


def test_normalize_rejects_unknown_event_name(tmp_path: Path) -> None:
    raw = {
        "event_name": "opencode.tool.vaporized",
        "status": "PASS",
        "timestamp_utc": "2026-12-19T04:00:00Z",
        "session_id": "ses-1",
    }
    with pytest.raises(NormalizationError):
        normalize_event(raw, **CTX, settings=_settings(tmp_path))


def test_normalize_requires_session_for_opencode_events(tmp_path: Path) -> None:
    raw = {
        "event_name": "opencode.tool.started",
        "status": "PASS",
        "timestamp_utc": "2026-12-19T04:00:00Z",
    }
    with pytest.raises(NormalizationError):
        normalize_event(raw, **CTX, settings=_settings(tmp_path))


def test_normalize_harness_event_does_not_require_session(tmp_path: Path) -> None:
    raw = {
        "event_name": "harness.checkpoint.created",
        "status": "PASS",
        "timestamp_utc": "2026-12-19T04:00:00Z",
    }
    env = normalize_event(raw, **CTX, settings=_settings(tmp_path))
    assert env.session_id == ""


def test_normalize_accepts_source_qualified_measurements(tmp_path: Path) -> None:
    raw = {
        "event_name": "opencode.message.completed",
        "status": "PASS",
        "timestamp_utc": "2026-12-19T04:00:00Z",
        "session_id": "ses-1",
        "input_tokens": 10,
        "output_tokens": 20,
        "measurement_source": "provider",
    }
    env = normalize_event(raw, **CTX, settings=_settings(tmp_path))
    assert env.input_tokens == 10
    assert env.output_tokens == 20
    assert env.measurement_source.value == "provider"


def test_normalize_rejects_bad_hash(tmp_path: Path) -> None:
    raw = {
        "event_name": "opencode.tool.completed",
        "status": "PASS",
        "timestamp_utc": "2026-12-19T04:00:00Z",
        "session_id": "ses-1",
        "tool_result_hash": "deadbeef",
    }
    with pytest.raises(NormalizationError):
        normalize_event(raw, **CTX, settings=_settings(tmp_path))


def test_normalize_rejects_unknown_field(tmp_path: Path) -> None:
    raw = {
        "event_name": "opencode.tool.completed",
        "status": "PASS",
        "timestamp_utc": "2026-12-19T04:00:00Z",
        "session_id": "ses-1",
        "invented": True,
    }
    with pytest.raises(NormalizationError):
        normalize_event(raw, **CTX, settings=_settings(tmp_path))
