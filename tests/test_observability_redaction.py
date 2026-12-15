import sys
from contextlib import nullcontext
from types import SimpleNamespace

import pytest
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import StatusCode

from loto.observability.mlflow_bridge import MlflowBridge
from loto.observability.tracing import TraceManager

MARKER = "synthetic-example-value"


def test_trace_exception_and_attributes():
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    manager = TraceManager.__new__(TraceManager)
    manager.tracer = provider.get_tracer("fixture")
    try:
        with pytest.raises(RuntimeError, match=MARKER):
            with manager.span("run.test", {"run.id": "run-1", "password": MARKER}):
                raise RuntimeError(MARKER)
        (span,) = exporter.get_finished_spans()
        assert span.status.status_code == StatusCode.ERROR
        assert span.attributes["run.id"] == "run-1"
        assert MARKER not in span.to_json()
        assert span.status.description is None
    finally:
        provider.shutdown()


def test_mlflow_exception_is_not_returned(monkeypatch):
    def fail(_uri):
        raise RuntimeError(MARKER)

    monkeypatch.setitem(sys.modules, "mlflow", SimpleNamespace(set_tracking_uri=fail))
    result = MlflowBridge("https://example.invalid", "fixture").record_run("run-1", {}, {}, [])
    assert result["enabled"] is False
    assert result["reason"] == "mlflow_error:RuntimeError"
    assert MARKER not in repr(result)


def test_mlflow_params_and_uri_are_redacted(monkeypatch):
    seen = {}
    uri = f"https://user:{MARKER}@example.invalid"
    monkeypatch.setitem(
        sys.modules,
        "mlflow",
        SimpleNamespace(
            set_tracking_uri=lambda value: seen.update(uri=value),
            set_experiment=lambda value: None,
            start_run=lambda **kwargs: nullcontext(
                SimpleNamespace(info=SimpleNamespace(run_id="id"))
            ),
            log_params=lambda value: seen.update(params=value),
            log_metrics=lambda value: seen.update(metrics=value),
            log_artifact=lambda value: None,
        ),
    )
    result = MlflowBridge(uri, "fixture").record_run(
        "run-1",
        {"model": "ridge", "password": MARKER, "nested": {"token": MARKER}},
        {"mae": 1.0},
        [],
    )
    assert result["enabled"] is True
    assert seen["uri"] == uri
    assert seen["params"]["model"] == "ridge"
    assert seen["metrics"] == {"mae": 1.0}
    assert MARKER not in repr(seen["params"])
    assert MARKER not in repr(result)


def test_missing_mlflow_is_degraded(monkeypatch):
    monkeypatch.setitem(sys.modules, "mlflow", None)
    result = MlflowBridge("https://example.invalid", "fixture").record_run("run-1", {}, {}, [])
    assert result["enabled"] is False
    assert result["reason"] == "mlflow_not_installed"
