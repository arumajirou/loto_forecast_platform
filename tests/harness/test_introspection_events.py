"""Wave G / G1: Introspection Event Contract — failing tests first (TDD RED)."""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from loto.harness.telemetry.introspection import (
    CoTPolicyViolation,
    EventStatus,
    IntrospectionEvent,
    IntrospectionEventError,
    IntrospectionEventType,
    IntrospectionJournal,
    OversizedPayloadError,
)

IDS = dict(run_id="run-1", session_id="sess-1", agent_id="agent-1", task_id="task-1")


def make_event(**overrides) -> IntrospectionEvent:
    base = {
        "event_type": IntrospectionEventType.DECISION,
        "status": EventStatus.COMPLETED,
        **IDS,
    }
    base.update(overrides)
    return IntrospectionEvent(**base)


def test_event_types_cover_required_eight() -> None:
    names = {t.name for t in IntrospectionEventType}
    assert names == {
        "OBSERVATION",
        "HYPOTHESIS",
        "EVIDENCE",
        "DECISION",
        "TOOL_EXECUTION",
        "REFLECTION",
        "LEARNING",
        "JUDGE_VERDICT",
    }


def test_stable_identity_and_required_identifiers() -> None:
    event = make_event()
    assert event.event_id  # stable explicit identity
    assert event.run_id == "run-1"
    assert event.session_id == "sess-1"
    assert event.agent_id == "agent-1"
    assert event.task_id == "task-1"
    with pytest.raises(IntrospectionEventError):
        make_event(run_id="")
    with pytest.raises(IntrospectionEventError):
        make_event(run_id=None)  # type: ignore[arg-type]


def test_utc_timestamp_is_timezone_aware() -> None:
    event = make_event()
    assert event.created_at.tzinfo is not None
    assert event.created_at.utcoffset() == timedelta(0)
    with pytest.raises(IntrospectionEventError):
        make_event(created_at=datetime(2026, 1, 1))  # naive datetime rejected


def test_schema_version_is_enforced() -> None:
    event = make_event()
    assert event.schema_version == "1.0"
    with pytest.raises(IntrospectionEventError):
        make_event(schema_version="2.0")


def test_parent_child_correlation() -> None:
    parent = make_event()
    child = make_event(parent_event_id=parent.event_id)
    assert child.parent_event_id == parent.event_id
    with pytest.raises(IntrospectionEventError):
        make_event(parent_event_id="not-a-uuid-hex")


def test_explicit_status_required() -> None:
    for status in ("started", "completed", "failed", "aborted"):
        assert EventStatus(status).value == status
    with pytest.raises(IntrospectionEventError):
        make_event(status="maybe")


def test_evidence_references_require_sha256() -> None:
    good = {"sha256": "a" * 64, "label": "pytest-log"}
    event = make_event(event_type=IntrospectionEventType.EVIDENCE, evidence_refs=[good])
    assert event.evidence_refs[0]["sha256"] == "a" * 64
    with pytest.raises(IntrospectionEventError):
        make_event(evidence_refs=[{"sha256": "zz", "label": "x"}])
    with pytest.raises(IntrospectionEventError):
        make_event(evidence_refs=[{"label": "missing-hash"}])


def test_payload_is_bounded(tmp_path: Path) -> None:
    journal = IntrospectionJournal(tmp_path / "events.jsonl", max_payload_bytes=64)
    big = make_event(payload={"blob": "x" * 100})
    with pytest.raises(OversizedPayloadError):
        journal.append(big)
    small = make_event(payload={"blob": "x" * 10})
    journal.append(small)


def test_no_unrestricted_private_chain_of_thought() -> None:
    cot_payload = {"chain_of_thought": "I will now reason step by step..."}
    with pytest.raises(CoTPolicyViolation):
        make_event(event_type=IntrospectionEventType.REFLECTION, payload=cot_payload)
    # Explicit opt-in is still required and recorded.
    allowed = IntrospectionEvent(
        event_type=IntrospectionEventType.REFLECTION,
        status=EventStatus.COMPLETED,
        payload=cot_payload,
        allow_raw_cot=True,
        **IDS,
    )
    assert allowed.payload["chain_of_thought"]
    with pytest.raises(CoTPolicyViolation):
        IntrospectionEvent(
            event_type=IntrospectionEventType.REFLECTION,
            status=EventStatus.COMPLETED,
            payload={"internal_monologue": "private"},
            **IDS,
        )


def test_idempotent_append(tmp_path: Path) -> None:
    journal = IntrospectionJournal(tmp_path / "events.jsonl")
    event = make_event()
    journal.append(event)
    journal.append(event)  # duplicate identity: no-op
    lines = (tmp_path / "events.jsonl").read_text().strip().splitlines()
    assert len(lines) == 1
    record = json.loads(lines[0])
    assert record["event_id"] == event.event_id
    # Same identity with different content is a conflict, not silent overwrite.
    from dataclasses import replace as dc_replace

    conflicting = dc_replace(event, payload={"note": "different"})
    assert conflicting.event_id == event.event_id
    with pytest.raises(IntrospectionEventError):
        journal.append(conflicting)


def test_journal_rejects_malformed_and_writes_utc_records(tmp_path: Path) -> None:
    journal = IntrospectionJournal(tmp_path / "events.jsonl")
    journal.append(make_event())
    with pytest.raises(IntrospectionEventError):
        journal.append({"event_id": "broken"})  # type: ignore[arg-type]
    record = json.loads((tmp_path / "events.jsonl").read_text().strip())
    assert record["created_at"].endswith("+00:00")
    assert set(record) >= {
        "schema_version",
        "event_id",
        "event_type",
        "status",
        "run_id",
        "session_id",
        "agent_id",
        "task_id",
        "created_at",
        "payload",
        "evidence_refs",
    }


def test_secret_redaction_in_payload(tmp_path: Path) -> None:
    journal = IntrospectionJournal(tmp_path / "events.jsonl")
    journal.append(make_event(payload={"api_key": "sk-live-abc123"}))
    record = json.loads((tmp_path / "events.jsonl").read_text().strip())
    assert "sk-live-abc123" not in record["payload"]["api_key"]
    assert "REDACTED" in record["payload"]["api_key"]
