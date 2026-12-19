"""OPC-07 observability pipeline tests (TDD, written first)."""

from __future__ import annotations

import json

import pytest
from prometheus_client import CollectorRegistry

from loto.harness.telemetry.observability import (
    NormalizedEvent,
    ObservabilityError,
    ObservabilityPipeline,
    ObserverMetrics,
    validate_dashboard_panels,
)


def make_event(**overrides) -> NormalizedEvent:
    fields: dict = {
        "component": "adapter.opencode",
        "event_type": "tool.invoked",
        "payload": {"tool": "execute", "status": "ok"},
        "run_id": "run-1",
        "task_id": "task-1",
        "session_id": "sess-1",
    }
    fields.update(overrides)
    return NormalizedEvent.model_validate(fields)


def make_pipeline(journal=None, exporter=None, registry=None):
    reg = registry or CollectorRegistry()
    metrics = ObserverMetrics(registry=reg)
    entries: list = journal if journal is not None else []
    pipeline = ObservabilityPipeline(
        metrics=metrics,
        journal=entries.append if journal is None else journal,
        exporter=exporter,
    )
    return pipeline, metrics, entries, reg


def test_normalized_event_schema() -> None:
    event = make_event()
    assert event.schema_version == "1.0"
    with pytest.raises(ValueError):
        make_event(event_type="unknown event!")


def test_no_high_cardinality_labels_in_metrics() -> None:
    registry = CollectorRegistry()
    metrics = ObserverMetrics(registry=registry)
    with pytest.raises(ObservabilityError) as exc:
        metrics.events.labels(run_id="r", component="c", status="ok")
    assert "HIGH_CARDINALITY_LABEL" in str(exc.value)
    # allowed labels work
    metrics.events.labels(component="adapter.opencode", status="ok").inc()


def test_missing_exporter_marks_degraded_and_visible() -> None:
    pipeline, metrics, entries, _ = make_pipeline(exporter=None)
    pipeline.emit(make_event())
    assert len(entries) == 1  # journal still written
    assert pipeline.degraded is True
    status = pipeline.report_status()
    assert status["observer_enabled"] == 0
    assert status["dropped_total"] >= 1


def test_exporter_outage_retries_and_counts_drops() -> None:
    calls = []

    def flaky(_event) -> None:
        calls.append(1)
        raise RuntimeError("exporter down")

    pipeline, metrics, _, _ = make_pipeline(exporter=flaky)
    pipeline.emit(make_event())
    assert len(calls) == 3  # 1 attempt + 2 bounded retries
    assert pipeline.report_status()["dropped_total"] == 1
    # non-formal interactive work not blocked: emit did not raise
    assert pipeline.degraded is True


def test_trace_correlation_carried_into_journal() -> None:
    pipeline, _, entries, _ = make_pipeline()
    pipeline.emit(make_event(run_id="run-42", task_id="task-7", session_id="sess-9"))
    record = entries[0]
    assert record.run_id == "run-42"
    assert record.task_id == "task-7"
    assert record.session_id == "sess-9"


def test_payload_redacted_before_persistence() -> None:
    pipeline, _, entries, _ = make_pipeline()
    event = make_event(payload={"token": "sk-abcdefghijklmnop1234567890"})
    pipeline.emit(event)
    assert "sk-abcdefghijklmnop1234567890" not in json.dumps(entries[0].payload)


def test_journal_failure_blocks_formal_completion() -> None:
    def broken_journal(_event) -> None:
        raise OSError("disk gone")

    pipeline, _, _, _ = make_pipeline(journal=broken_journal)
    with pytest.raises(ObservabilityError) as exc:
        pipeline.emit(make_event())
    assert "JOURNAL_FAILURE" in str(exc.value)


def test_dashboard_panels_require_metadata() -> None:
    valid = {
        "title": "Observer health",
        "source": "loto_harness_observer_enabled",
        "unit": "ratio",
        "purpose": "observer disabled/degraded visibility",
        "threshold_rationale": "alert when enabled < 1",
        "runbook": "docs/runbooks/observer.md",
    }
    validate_dashboard_panels([valid])
    with pytest.raises(ObservabilityError) as exc:
        validate_dashboard_panels([{k: v for k, v in valid.items() if k != "runbook"}])
    assert "DASHBOARD_PANEL_INVALID" in str(exc.value)
