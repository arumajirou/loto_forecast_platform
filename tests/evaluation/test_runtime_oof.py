from __future__ import annotations

import hashlib
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from loto.evaluation.metric_registry import REQUIRED_BASELINE_IDS
from loto.evaluation.prediction_seal import seal_prediction_record, verify_sealed_prediction
from loto.evaluation.protocol_v2 import IdentityRef
from loto.evaluation.runtime_lifecycle import RuntimeCapability, RuntimeIdentity
from loto.evaluation.runtime_manifest import RuntimeManifest
from loto.evaluation.runtime_oof import PairedStep, evaluate_paired_oof


def step(end: int, **changes) -> PairedStep:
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
    def describe(self):
        return RuntimeCapability("fixture", "a" * 40, ("mini",), ("univariate",), ("cpu",), 1)

    def load(self, manifest):
        return RuntimeIdentity("a" * 40, "cpu", "e" * 64, "f" * 64)

    def fit(self, history):
        assert np.all(history == 1)

    def predict(self, horizon):
        return np.array([2.0])

    def unload(self):
        pass


def test_paired_oof_persists_summary(tmp_path: Path):
    steps = [step(20), step(21)]

    def actual(manifest):
        assert len(list(tmp_path.glob(f"{manifest.run_id}*.prediction.seal.json"))) == 8
        return 2

    result = evaluate_paired_oof(steps, tmp_path, lambda _: FixtureAdapter(), actual)
    assert result["metrics"]["hit_at_1"] == 1.0
    assert result["metrics"]["mae"] == 0.0
    assert set(result["baselines"]) == set(REQUIRED_BASELINE_IDS)
    assert len(result["rows"]) == 2
    assert (
        hashlib.sha256(Path(result["summary_path"]).read_bytes()).hexdigest()
        == result["summary_sha256"]
    )
    assert result["formal_acceptance"] is False


def test_paired_oof_binds_each_actual_after_sealing(tmp_path: Path):
    steps = [step(20), step(21)]
    seen = []

    def actual(manifest):
        assert len(list(tmp_path.glob(f"{manifest.run_id}*.prediction.seal.json"))) == 8
        seen.append(manifest.test_start)
        return {20: 1, 21: 5}[manifest.test_start]

    result = evaluate_paired_oof(steps, tmp_path, lambda _: FixtureAdapter(), actual)
    assert seen == [20, 21]
    assert [row["metrics"]["mae"] for row in result["rows"]] == [1.0, 3.0]
    assert result["metrics"] == {
        "hit_at_1": 0.5,
        "mae": 2.0,
        "mse": 5.0,
        "rmse": np.sqrt(5.0),
    }


@pytest.mark.parametrize("case", ["duplicate", "reverse", "seed", "history", "run_id"])
def test_invalid_inventory_never_reads_actual(tmp_path, case):
    first, second = step(20), step(21)
    if case == "duplicate":
        second = step(20)
    elif case == "reverse":
        first, second = second, first
    elif case == "seed":
        second = step(21, seed=43)
    elif case == "history":
        second.history.iloc[0, 0] = 2
    else:
        second = step(21, run_id=first.manifest.run_id)
    with pytest.raises(ValueError):
        evaluate_paired_oof(
            [first, second],
            tmp_path,
            lambda _: pytest.fail("model constructed"),
            lambda _: pytest.fail("actual read"),
        )
    assert not list(tmp_path.iterdir())


def test_tampered_timestamp_rejected(tmp_path):
    import json

    sealed = seal_prediction_record(
        tmp_path,
        stem="fixture",
        record={
            "prediction": [1],
            "target_actual_included": False,
        },
    )
    payload = json.loads(sealed.seal_path.read_bytes())
    payload["sealed_at_utc"] = "invalid"
    sealed.seal_path.write_text(json.dumps(payload))
    with pytest.raises(ValueError, match="timestamp"):
        verify_sealed_prediction(sealed)
