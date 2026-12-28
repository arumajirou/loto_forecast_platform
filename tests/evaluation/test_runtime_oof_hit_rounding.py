from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest

import loto.evaluation.runtime_oof as runtime_oof
from loto.evaluation.metric_registry import REQUIRED_BASELINE_IDS
from loto.evaluation.protocol_v2 import IdentityRef
from loto.evaluation.runtime_lifecycle import RuntimeCapability, RuntimeIdentity
from loto.evaluation.runtime_manifest import RuntimeManifest
from loto.evaluation.runtime_oof import PairedStep, evaluate_paired_oof


def step(end: int, **changes: Any) -> PairedStep:
    manifest = RuntimeManifest.model_validate(
        dict(
            game="mini",
            series_id="n1",
            model_id="fixture",
            model_revision="a" * 40,
            dataset=IdentityRef(identity="fixture", sha256="b" * 64),
            protocol_hash="c" * 64,
            feature_hash="d" * 64,
            environment_hash="e" * 64,
            parameter_hash="f" * 64,
            git_commit="a" * 40,
            mode="univariate",
            fold_id=f"fold-{end}",
            seed=42,
            train_start=0,
            train_end=end,
            test_start=end,
            horizon=1,
            development_rows=24,
            device="cpu",
            cpu_count=1,
            gpu_count=0,
            wall_time_seconds=60,
        )
        | changes
    )
    return PairedStep(
        manifest,
        pd.DataFrame(
            [[1, 5, 10, 15, 20]] * end,
            columns=["n1", "n2", "n3", "n4", "n5"],
        ),
    )


class FixtureAdapter:
    def __init__(self, prediction: float) -> None:
        self.prediction = prediction

    def describe(self) -> RuntimeCapability:
        return RuntimeCapability("fixture", "a" * 40, ("mini",), ("univariate",), ("cpu",), 1)

    def load(self, _manifest: RuntimeManifest) -> RuntimeIdentity:
        return RuntimeIdentity("a" * 40, "cpu", "e" * 64, "f" * 64)

    def fit(self, history: np.ndarray) -> None:
        assert np.all(history == 1)

    def predict(self, _horizon: int) -> np.ndarray:
        return np.array([self.prediction])

    def unload(self) -> None:
        pass


def use_baseline_value(monkeypatch: pytest.MonkeyPatch, value: float) -> None:
    def predict(_manifest: RuntimeManifest, _history: pd.DataFrame) -> dict[str, np.ndarray]:
        return {key: np.full(5, value) for key in REQUIRED_BASELINE_IDS}

    monkeypatch.setattr(runtime_oof, "predict_required_baselines", predict)


def test_fractional_model_prediction_is_rounded_in_summary(tmp_path: Path) -> None:
    result = evaluate_paired_oof([step(20)], tmp_path, lambda _: FixtureAdapter(2.3), lambda _: 1)
    assert result["rows"][0]["metrics"]["hit_at_1"] == 1.0
    assert result["metrics"]["hit_at_1"] == 1.0


def test_summary_model_hit_is_mean_of_row_hits(tmp_path: Path) -> None:
    def actual(manifest: RuntimeManifest) -> int:
        return {20: 1, 21: 5}[manifest.test_start]

    result = evaluate_paired_oof(
        [step(20), step(21)], tmp_path, lambda _: FixtureAdapter(2.3), actual
    )
    row_hits = [row["metrics"]["hit_at_1"] for row in result["rows"]]
    assert row_hits == [1.0, 0.0]
    assert result["metrics"]["hit_at_1"] == 0.5


def test_fractional_baseline_is_rounded_for_hit_and_delta(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    use_baseline_value(monkeypatch, 2.3)
    result = evaluate_paired_oof([step(20)], tmp_path, lambda _: FixtureAdapter(5.3), lambda _: 1)
    for key in REQUIRED_BASELINE_IDS:
        assert result["baselines"][key]["hit_at_1"] == 1.0
        assert result["hit_at_1_delta"][key] == -1.0
        assert result["rows"][0]["baseline_errors"][key] == pytest.approx(1.3)


def test_error_metrics_keep_raw_fractional_values(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    use_baseline_value(monkeypatch, 2.3)
    result = evaluate_paired_oof([step(20)], tmp_path, lambda _: FixtureAdapter(2.3), lambda _: 1)
    assert result["metrics"]["mae"] == pytest.approx(1.3)
    assert result["metrics"]["mse"] == pytest.approx(1.69)
    assert result["metrics"]["rmse"] == pytest.approx(np.sqrt(1.69))
    baseline_errors = result["rows"][0]["baseline_errors"]
    assert baseline_errors
    assert all(value == pytest.approx(1.3) for value in baseline_errors.values())
