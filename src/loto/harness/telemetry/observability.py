"""OPC-07 observability pipeline.

Normalizes adapter events, assigns correlation context, validates schemas,
redacts secrets, appends to the required evidence journal, and exports to
configured sinks (Prometheus/Grafana via the existing telemetry stack).
High-cardinality identifiers (run/task/session ids) are correlation fields on
journal records only and are rejected as metric label keys. Exporter outages
are bounded, counted and surfaced as degraded/observer-disabled states; the
required journal never silently drops (failure blocks formal completion).
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from prometheus_client import REGISTRY, Counter, Gauge
from pydantic import BaseModel, ConfigDict, Field

from ..errors import HarnessError
from ..security import redact_text

_HIGH_CARDINALITY = frozenset(
    {
        "run_id",
        "task_id",
        "session_id",
        "request_id",
        "event_id",
        "correlation_id",
        "trace_id",
        "span_id",
        "user_id",
        "conversation_id",
    }
)
_SENSITIVE_KEYS = frozenset(
    {
        "token",
        "api_key",
        "apikey",
        "secret",
        "password",
        "authorization",
        "cookie",
        "access_token",
    }
)
_PANEL_REQUIRED_FIELDS = (
    "title",
    "source",
    "unit",
    "purpose",
    "threshold_rationale",
    "runbook",
)


class ObservabilityError(HarnessError):
    """Raised on cardinality violations, journal failure or invalid dashboards."""


class NormalizedEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    __test__ = False

    schema_version: str = Field(default="1.0", pattern=r"^1\.0$")
    component: str = Field(min_length=1)
    event_type: str = Field(pattern=r"^[a-z][a-z0-9_.]*$")
    payload: dict[str, Any] = Field(default_factory=dict)
    run_id: str | None = None
    task_id: str | None = None
    session_id: str | None = None


def _check_label_names(names: dict[str, Any] | set[str]) -> None:
    bad = _HIGH_CARDINALITY & set(names)
    if bad:
        raise ObservabilityError(f"HIGH_CARDINALITY_LABEL: {sorted(bad)}")


class _GuardedLabels:
    """Delegates to a prometheus counter but rejects high-cardinality keys."""

    def __init__(self, counter: Counter) -> None:
        self._counter = counter

    def labels(self, **label_values: Any) -> Any:
        _check_label_names(label_values)
        return self._counter.labels(**label_values)


class ObserverMetrics:
    """Reuses the existing Prometheus stack with guarded label cardinality."""

    def __init__(self, registry=REGISTRY) -> None:
        self.events: _GuardedLabels = _GuardedLabels(
            Counter(
                "loto_harness_events_total",
                "Normalized observability events",
                ["component", "status"],
                registry=registry,
            )
        )
        self.journal_appends: _GuardedLabels = _GuardedLabels(
            Counter(
                "loto_harness_journal_appends_total",
                "Evidence journal appends",
                ["component"],
                registry=registry,
            )
        )
        self.export_dropped: _GuardedLabels = _GuardedLabels(
            Counter(
                "loto_harness_export_dropped_total",
                "Events dropped due to exporter outage",
                ["component"],
                registry=registry,
            )
        )
        self.observer_enabled: Gauge = Gauge(
            "loto_harness_observer_enabled",
            "1 when an export sink is configured, 0 when disabled/degraded",
            registry=registry,
        )


def _redact_value(value: Any) -> Any:
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, dict):
        return {
            key: "[REDACTED]" if key.lower() in _SENSITIVE_KEYS else _redact_value(item)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [_redact_value(item) for item in value]
    return value


def validate_dashboard_panels(panels: list[dict[str, Any]]) -> None:
    for panel in panels:
        missing = [f for f in _PANEL_REQUIRED_FIELDS if not str(panel.get(f, "")).strip()]
        if missing:
            raise ObservabilityError(f"DASHBOARD_PANEL_INVALID: missing {missing}")


class ObservabilityPipeline:
    def __init__(
        self,
        *,
        metrics: ObserverMetrics,
        journal: Callable[[NormalizedEvent], None],
        exporter: Callable[[NormalizedEvent], None] | None = None,
        max_retries: int = 2,
    ) -> None:
        if max_retries < 0:
            raise ValueError("max_retries must be non-negative")
        self._metrics = metrics
        self._journal = journal
        self._exporter = exporter
        self._max_retries = max_retries
        self._degraded = exporter is None
        self._dropped = 0
        metrics.observer_enabled.set(0 if exporter is None else 1)

    @property
    def degraded(self) -> bool:
        return self._degraded

    def emit(self, event: NormalizedEvent) -> None:
        redacted = event.model_copy(update={"payload": _redact_value(event.payload)})
        try:
            self._journal(redacted)
        except Exception as exc:  # required evidence journal: never silent
            raise ObservabilityError(f"JOURNAL_FAILURE: {exc}") from exc
        self._metrics.journal_appends.labels(component=event.component).inc()
        self._metrics.events.labels(component=event.component, status="accepted").inc()
        if self._exporter is None:
            self._dropped += 1
            self._metrics.export_dropped.labels(component=event.component).inc()
            return
        for _attempt in range(self._max_retries + 1):
            try:
                self._exporter(redacted)
                return
            except Exception:
                continue
        self._dropped += 1
        self._degraded = True
        self._metrics.export_dropped.labels(component=event.component).inc()

    def report_status(self) -> dict[str, Any]:
        return {
            "observer_enabled": 0 if self._exporter is None else 1,
            "degraded": self._degraded,
            "dropped_total": self._dropped,
        }
