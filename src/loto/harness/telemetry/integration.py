"""Wave G / G2: Observability Integration.

Bridges the G1 introspection event contract into the existing observability
stack: local JSONL evidence is written FIRST (never lost on exporter failure),
then records are pushed to pluggable exporters (OTel span sinks, MLflow) with
isolated failures, bounded retries, secret redaction and low-cardinality
metrics. Reuses ``IntrospectionJournal`` (redaction, idempotency),
``redact_text`` and the ``src/loto/observability`` TraceManager/MlflowBridge
contracts via dependency injection.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Protocol

from ..security import redact_text
from .introspection import (
    EventStatus,
    IntrospectionEvent,
    IntrospectionEventError,
    IntrospectionEventType,
    IntrospectionJournal,
)

logger = logging.getLogger(__name__)

EXIT_CODE_CLASSES = ("na", "zero", "one", "many")


class Exporter(Protocol):
    def export(self, record: dict[str, Any]) -> None: ...


class MlflowBridgeLike(Protocol):
    def record_run(
        self,
        run_name: str,
        params: dict[str, Any],
        metrics: dict[str, float],
        artifacts: list[str | Path],
    ) -> dict[str, Any]: ...


def classify_exit_code(exit_code: int | None) -> str:
    if exit_code is None:
        return "na"
    if exit_code == 0:
        return "zero"
    if exit_code == 1:
        return "one"
    return "many"


class OtelSpanSink:
    """Exports introspection records as OTel spans (tracer injectable for tests)."""

    def __init__(self, tracer: Any | None = None) -> None:
        self._tracer = tracer

    def _get_tracer(self) -> Any:
        if self._tracer is None:
            from opentelemetry import trace  # lazy: optional dependency

            self._tracer = trace.get_tracer("loto.harness.introspection")
        return self._tracer

    def export(self, record: dict[str, Any]) -> None:
        tracer = self._get_tracer()
        name = f"introspection.{record.get('event_type', 'unknown')}"
        with tracer.start_span(name) as span:
            for key in (
                "event_id",
                "parent_event_id",
                "run_id",
                "session_id",
                "agent_id",
                "task_id",
            ):
                value = record.get(key)
                if value is not None:
                    span.set_attribute(key, value)
            span.set_attribute("status", record.get("status", ""))


class HarnessObservabilityBridge:
    """Local-first evidence journal with isolated, bounded remote export."""

    def __init__(
        self,
        journal_path: str | Path,
        *,
        exporters: Sequence[Exporter] | None = None,
        max_export_retries: int = 2,
        mlflow_bridge: MlflowBridgeLike | None = None,
        run_id: str = "run",
        session_id: str = "session",
        agent_id: str = "agent",
        task_id: str = "task",
    ) -> None:
        if max_export_retries < 1:
            raise ValueError("max_export_retries must be >= 1")
        self._journal = IntrospectionJournal(journal_path)
        self._exporters = list(exporters or [])
        self._max_export_retries = max_export_retries
        self._mlflow = mlflow_bridge
        self._identifiers = {
            "run_id": run_id,
            "session_id": session_id,
            "agent_id": agent_id,
            "task_id": task_id,
        }
        self.export_failures = 0

    def record_event(self, event: IntrospectionEvent) -> IntrospectionEvent:
        if not isinstance(event, IntrospectionEvent):
            raise IntrospectionEventError("MALFORMED_EVENT")
        # Local evidence first: survives any exporter failure.
        self._journal.append(event)
        record = event.to_record()
        for exporter in self._exporters:
            self._export_with_retries(exporter, record)
        return event

    def _export_with_retries(self, exporter: Exporter, record: dict[str, Any]) -> None:
        for _ in range(self._max_export_retries):
            try:
                exporter.export(record)
                return
            except Exception as exc:  # isolation: never propagate
                logger.debug("exporter failure (isolated): %s", redact_text(str(exc)))
        self.export_failures += 1

    def record_tool_execution(
        self,
        *,
        tool_name: str,
        status: EventStatus,
        exit_code: int | None = None,
        command_digest: str | None = None,
        parent_event_id: str | None = None,
        payload: dict[str, Any] | None = None,
    ) -> IntrospectionEvent:
        body: dict[str, Any] = {"tool": tool_name, "exit_code": exit_code}
        if command_digest is not None:
            body["command_digest"] = command_digest
        if payload:
            body.update(payload)
        event = IntrospectionEvent(
            event_type=IntrospectionEventType.TOOL_EXECUTION,
            status=status,
            parent_event_id=parent_event_id,
            payload=body,
            run_id=self._identifiers["run_id"],
            session_id=self._identifiers["session_id"],
            agent_id=self._identifiers["agent_id"],
            task_id=self._identifiers["task_id"],
        )
        return self.record_event(event)

    def record_mlflow_run(
        self,
        run_name: str,
        params: dict[str, Any],
        metrics: dict[str, float],
        artifacts: list[str | Path],
    ) -> dict[str, Any]:
        if self._mlflow is None:
            return {"enabled": False, "reason": "mlflow_not_configured"}
        try:
            return self._mlflow.record_run(run_name, params, metrics, artifacts)
        except Exception as exc:  # isolation
            self.export_failures += 1
            logger.debug("mlflow failure (isolated): %s", redact_text(str(exc)))
            return {"enabled": False, "error": redact_text(str(exc))}

    def metric_labels(self, event: IntrospectionEvent) -> dict[str, str]:
        exit_code = event.payload.get("exit_code") if isinstance(event.payload, dict) else None
        labels = {
            "event_type": event.event_type.value,
            "status": event.status.value,
            "exit_code_class": classify_exit_code(
                exit_code if isinstance(exit_code, int) else None
            ),
        }
        return {k: v for k, v in labels.items() if len(v) <= 32}
