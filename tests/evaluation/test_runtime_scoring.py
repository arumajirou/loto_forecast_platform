from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from loto.evaluation.protocol_v2 import IdentityRef
from loto.evaluation.runtime_lifecycle import RuntimePrediction
from loto.evaluation.runtime_manifest import RuntimeManifest
from loto.evaluation.runtime_scoring import score_sealed_series, seal_runtime_prediction


def manifest() -> RuntimeManifest:
    return RuntimeManifest(
        game="mini",
        series_id="n1",
        model_id="fixture",
        model_revision="a" * 40,
        dataset=IdentityRef(identity="fixture", sha256="b" * 64),
        protocol_hash="c" * 64,
        feature_hash="d" * 64,
        environment_hash="e" * 64,
        parameter_hash="f" * 64,
        git_commit="1" * 40,
        mode="univariate",
        fold_id="fold-1",
        seed=42,
        train_start=0,
        train_end=3,
        test_start=3,
        horizon=2,
        development_rows=5,
        device="cpu",
        cpu_count=1,
        gpu_count=0,
        wall_time_seconds=60,
    )


STAGES = ("DESCRIBED", "LOADED", "FITTED", "PREDICTED", "VALIDATED", "UNLOADED")


def test_scores_after_seal(tmp_path: Path) -> None:
    request = manifest()
    sealed = seal_runtime_prediction(tmp_path, request, RuntimePrediction((2.0, 4.0), STAGES))

    def actuals(indexes):
        assert indexes == (3, 4)
        assert sealed.record_path.is_file() and sealed.seal_path.is_file()
        return np.array([3.0, 6.0])

    metrics = score_sealed_series(request, sealed, actuals)
    assert metrics == {"hit_at_1": 0.5, "mae": 1.5, "mse": 2.5, "rmse": np.sqrt(2.5)}


@pytest.mark.parametrize("case", ["tamper", "missing_seal", "wrong_run"])
def test_invalid_seal_never_reads_actuals(tmp_path: Path, case: str) -> None:
    request = manifest()
    sealed = seal_runtime_prediction(tmp_path, request, RuntimePrediction((2.0, 4.0), STAGES))
    if case == "tamper":
        sealed.record_path.write_bytes(sealed.record_path.read_bytes() + b" ")
    elif case == "missing_seal":
        sealed.seal_path.unlink()
    else:
        request = manifest()
    with pytest.raises((ValueError, FileNotFoundError)):
        score_sealed_series(request, sealed, lambda _: pytest.fail("actuals opened"))


@pytest.mark.parametrize(
    "values,stages",
    [
        ((2.0,), STAGES),
        ((2.0, float("nan")), STAGES),
        ((2.0, 4.0), STAGES[:-1]),
    ],
)
def test_invalid_prediction_never_sealed(tmp_path: Path, values, stages) -> None:
    with pytest.raises(ValueError):
        seal_runtime_prediction(tmp_path, manifest(), RuntimePrediction(values, stages))
    assert not list(tmp_path.iterdir())


def test_mutation_during_actual_read_rejected(tmp_path: Path) -> None:
    request = manifest()
    sealed = seal_runtime_prediction(tmp_path, request, RuntimePrediction((2.0, 4.0), STAGES))

    def actuals(_):
        sealed.record_path.write_bytes(b"{}")
        return np.array([3.0, 6.0])

    with pytest.raises(ValueError):
        score_sealed_series(request, sealed, actuals)


@pytest.mark.parametrize("actual", [np.ones(1), np.array([1.0, np.inf]), np.ones(2, dtype=bool)])
def test_invalid_actuals_rejected(tmp_path: Path, actual) -> None:
    request = manifest()
    sealed = seal_runtime_prediction(tmp_path, request, RuntimePrediction((2.0, 4.0), STAGES))
    with pytest.raises(ValueError):
        score_sealed_series(request, sealed, lambda _: actual)
