from __future__ import annotations

import numpy as np
import pytest

from loto.evaluation.runtime_auto_adapter import AUTO_ROUTES, AutoSeriesRuntime
from loto.evaluation.runtime_registry import build_series_runtime


@pytest.mark.parametrize("model_id", sorted(AUTO_ROUTES))
@pytest.mark.parametrize("backend", ["optuna", "ray"])
def test_auto_route_identity(model_id, backend):
    adapter = AutoSeriesRuntime(model_id, "a" * 40, backend=backend)
    assert adapter.describe().model_id == model_id
    assert adapter.describe().devices == ("cpu",)
    assert build_series_runtime(model_id, "a" * 40).describe().model_id == model_id


@pytest.mark.parametrize(
    "kwargs",
    [
        {"trials": 1},
        {"trials": 13},
        {"trials": True},
        {"max_steps": 0},
        {"max_steps": 201},
        {"input_size": 3},
        {"validation_size": 1},
        {"backend": "unknown"},
    ],
)
def test_invalid_budget(kwargs):
    with pytest.raises(ValueError):
        AutoSeriesRuntime("nf-auto-rnn", "a" * 40, **kwargs)


def test_inner_validation_never_uses_external_history():
    adapter = AutoSeriesRuntime("nf-auto-rnn", "a" * 40)

    class RecordingRuntime:
        def fit(self, df, val_size):
            assert df["ds"].tolist() == list(range(40))
            assert df["y"].tolist() == list(range(40))
            assert val_size == 4

    adapter._runtime = RecordingRuntime()
    adapter.fit(np.arange(40, dtype=float))
    assert adapter._length == 40


def test_short_history_rejected_before_fit():
    adapter = AutoSeriesRuntime("nf-auto-rnn", "a" * 40)
    adapter._runtime = object()
    with pytest.raises(ValueError):
        adapter.fit(np.arange(20, dtype=float))


def test_backend_is_part_of_parameter_identity():
    first = AutoSeriesRuntime("nf-auto-rnn", "a" * 40)
    second = AutoSeriesRuntime("nf-auto-rnn", "a" * 40, backend="ray")
    assert first.parameter_hash != second.parameter_hash
