"""Explicit routing for the currently implemented series adapters."""

from __future__ import annotations

from loto.evaluation.runtime_auto_adapter import AUTO_ROUTES, AutoSeriesRuntime
from loto.evaluation.runtime_cpu_adapter import RidgeLagRuntime
from loto.evaluation.runtime_lifecycle import SeriesRuntime
from loto.evaluation.runtime_mlforecast_adapter import MLForecastSeriesRuntime
from loto.evaluation.runtime_neural_adapter import NEURAL_ROUTES, NeuralSeriesRuntime
from loto.evaluation.runtime_stats_adapter import SUPPORTED, StatsSeriesRuntime


def supported_runtime_ids() -> tuple[str, ...]:
    return tuple(
        sorted(
            {
                "ridge-position",
                "mlforecast-ridge",
                "mlforecast-lightgbm",
                *SUPPORTED,
                *NEURAL_ROUTES,
                *AUTO_ROUTES,
            }
        )
    )


def build_series_runtime(model_id: str, revision: str) -> SeriesRuntime:
    """Return a fresh default-parameter adapter; never substitute another model."""
    if model_id == "ridge-position":
        return RidgeLagRuntime(revision)
    if model_id in SUPPORTED:
        return StatsSeriesRuntime(model_id, revision)
    if model_id in {"mlforecast-ridge", "mlforecast-lightgbm"}:
        return MLForecastSeriesRuntime(model_id, revision)
    if model_id in NEURAL_ROUTES:
        return NeuralSeriesRuntime(model_id, revision)
    if model_id in AUTO_ROUTES:
        return AutoSeriesRuntime(model_id, revision)
    raise ValueError(f"unsupported series runtime: {model_id}")
