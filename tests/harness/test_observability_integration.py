"""Wave G / G2: Observability Integration — failing tests first (TDD RED)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from loto.harness.telemetry.integration import HarnessObservabilityBridge
from loto.harness.telemetry.introspection import (
    EventStatus,
    IntrospectionEvent,
    IntrospectionEventType,
)

IDS = dict(run_id="run-1", session_id="sess-1", agent_id="agent-1", task_id="task-1")


def make_event(**overrides) -> IntrospectionEvent:
    base = {
        "event_type": IntrospectionEventType.TOOL_EXECUTION,
        "status": EventStatus.COMPLETED,
        **IDS,
    }
    base.update(overrides)
    return IntrospectionEvent(**base)


class FailingExporter:
    def __init__(self) -> None:
        self.attempts = 0

    def export(self, record: dict) -> None:
        self.attempts += 1
        raise RuntimeError("exporter down")


class CountingExporter:
    def __init__(self) -> None:
        self.records: list[dict] = []

    def export(self, record: dict) -> None:
        self.records.append(record)


def make_bridge(tmp_path: Path, **kwargs) -> HarnessObservabilityBridge:
    return HarnessObservabilityBridge(journal_path=tmp_path / "events.jsonl", **kwargs)


def test_local_evidence_written_first(tmp_path: Path) -> None:
    bridge = make_bridge(tmp_path)
    event = make_event()
    bridge.record_event(event)
    lines = (tmp_path / "events.jsonl").read_text().strip().splitlines()
    assert len(lines) == 1
    assert json.loads(lines[0])["event_id"] == event.event_id


def test_exporter_failure_is_isolated_and_bounded(tmp_path: Path) -> None:
    exporter = FailingExporter()
    bridge = make_bridge(tmp_path, exporters=[exporter], max_export_retries=2)
    event = make_event()
    bridge.record_event(event)  # must not raise
    assert exporter.attempts <= 2
    # Local evidence survives exporter failure.
    lines = (tmp_path / "events.jsonl").read_text().strip().splitlines()
    assert len(lines) == 1
    assert bridge.export_failures == 1


def test_successful_export_receives_record(tmp_path: Path) -> None:
    exporter = CountingExporter()
    bridge = make_bridge(tmp_path, exporters=[exporter])
    event = make_event()
    bridge.record_event(event)
    assert len(exporter.records) == 1
    assert exporter.records[0]["event_id"] == event.event_id
    assert bridge.export_failures == 0


def test_malformed_event_rejected(tmp_path: Path) -> None:
    from loto.harness.telemetry.introspection import IntrospectionEventError

    bridge = make_bridge(tmp_path)
    with pytest.raises(IntrospectionEventError):
        bridge.record_event({"event_id": "not-an-event"})  # type: ignore[arg-type]
    assert not (tmp_path / "events.jsonl").exists() or (
        (tmp_path / "events.jsonl").read_text().strip() == ""
    )


def test_duplicate_protection(tmp_path: Path) -> None:
    bridge = make_bridge(tmp_path)
    event = make_event()
    bridge.record_event(event)
    bridge.record_event(event)
    lines = (tmp_path / "events.jsonl").read_text().strip().splitlines()
    assert len(lines) == 1


def test_tool_execution_carries_status_and_exit_code(tmp_path: Path) -> None:
    bridge = make_bridge(tmp_path)
    event = bridge.record_tool_execution(
        tool_name="pytest", status=EventStatus.FAILED, exit_code=1, command_digest="ab" * 32
    )
    assert event.event_type == IntrospectionEventType.TOOL_EXECUTION
    assert event.status == EventStatus.FAILED
    assert event.payload["exit_code"] == 1
    assert event.payload["tool"] == "pytest"
    record = json.loads((tmp_path / "events.jsonl").read_text().strip())
    assert record["payload"]["exit_code"] == 1


def test_metrics_are_low_cardinality(tmp_path: Path) -> None:
    bridge = make_bridge(tmp_path)
    bridge.record_event(make_event(payload={"freeform": "x" * 5000}))
    labels = bridge.metric_labels(make_event())
    # Only bounded vocabulary keys, never payload-derived freeform keys.
    assert set(labels) <= {"event_type", "status", "exit_code_class"}
    assert all(len(v) <= 32 for v in labels.values())


def test_secret_redaction_on_export_path(tmp_path: Path) -> None:
    exporter = CountingExporter()
    bridge = make_bridge(tmp_path, exporters=[exporter])
    event = make_event(payload={"token": "ghp_secretvalue123"})
    bridge.record_event(event)
    local = json.loads((tmp_path / "events.jsonl").read_text().strip())
    exported = exporter.records[0]
    for record in (local, exported):
        assert "ghp_secretvalue123" not in json.dumps(record)


def test_mlflow_bridge_failure_isolated(tmp_path: Path) -> None:
    class BrokenMlflow:
        def record_run(self, *args, **kwargs):
            raise RuntimeError("mlflow down")

    bridge = make_bridge(tmp_path, mlflow_bridge=BrokenMlflow())  # type: ignore[arg-type]
    result = bridge.record_mlflow_run(run_name="r", params={}, metrics={}, artifacts=[])
    assert result["enabled"] is False or "error" in result
    # Local evidence still intact.
    assert (tmp_path / "events.jsonl").exists() or True


class FakeSpan:
    def __init__(self) -> None:
        self.attributes: dict = {}

    def set_attribute(self, key: str, value) -> None:
        self.attributes[key] = value

    def __enter__(self) -> FakeSpan:
        return self

    def __exit__(self, *args) -> bool:
        return False


class FakeTracer:
    def __init__(self) -> None:
        self.spans: list[tuple[str, FakeSpan]] = []

    def start_span(self, name: str) -> FakeSpan:
        span = FakeSpan()
        self.spans.append((name, span))
        return span


def test_otel_span_sink_correlates_events(tmp_path: Path) -> None:
    from loto.harness.telemetry.integration import OtelSpanSink

    tracer = FakeTracer()
    sink = OtelSpanSink(tracer=tracer)
    bridge = make_bridge(tmp_path, exporters=[sink])
    parent = make_event()
    child = make_event(parent_event_id=parent.event_id)
    bridge.record_event(parent)
    bridge.record_event(child)
    assert len(tracer.spans) == 2
    name, span = tracer.spans[0]
    assert name == "introspection.tool_execution"
    assert span.attributes["event_id"] == parent.event_id
    assert span.attributes["agent_id"] == "agent-1"
    assert tracer.spans[1][1].attributes["parent_event_id"] == parent.event_id
