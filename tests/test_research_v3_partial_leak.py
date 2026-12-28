"""T-5095 (issue #489): run_research trips a model above the fair Hit@±1 ceiling."""

from __future__ import annotations

import numpy as np
import pandas as pd

from loto.combinatorics.estimate import uniform_outcomes
from loto.game.geometry import GameGeometry, geometry_for
from loto.orchestration.research_v3 import (
    PositionPredictor,
    ResearchConfig,
    ResearchOutcome,
    run_research,
)

MINI: GameGeometry = geometry_for("mini")
N_TEST: int = 60
N_FAIR: int = 40
N_TRAIN: int = 5
TRAIN_ROW: np.ndarray = np.array([20.0, 21.0, 22.0, 23.0, 24.0])
CONSTANT: np.ndarray = np.array([3.0, 9.0, 16.0, 23.0, 29.0])
FAIR_CONSTANT: np.ndarray = np.array([2.0, 8.0, 16.0, 24.0, 30.0])
COPY_FRACTION: float = 0.4


def _frame(actual: np.ndarray) -> pd.DataFrame:
    rows = np.vstack([np.tile(TRAIN_ROW, (N_TRAIN, 1)), actual])
    return pd.DataFrame(rows, columns=MINI.column_names())


def _config(n_test: int) -> ResearchConfig:
    return ResearchConfig(
        game="mini",
        folds=1,
        test_size=n_test,
        min_train_size=N_TRAIN,
        gap=0,
        holdout_size=0,
        run_sentinel=True,
        n_boot=10,
    )


def _fair(n: int, seed: int) -> np.ndarray:
    return uniform_outcomes("mini", n_samples=n, seed=seed).astype(float)


def _copying_predictor(actual: np.ndarray, copy_mask: np.ndarray) -> PositionPredictor:
    def predict(train: pd.DataFrame, geometry: GameGeometry, n_test: int) -> np.ndarray:
        del train, geometry
        pred = np.tile(CONSTANT, (n_test, 1))
        mask = copy_mask[:n_test]
        pred[mask] = actual[:n_test][mask]
        return pred

    return predict


def _constant_predictor(value: np.ndarray) -> PositionPredictor:
    def predict(train: pd.DataFrame, geometry: GameGeometry, n_test: int) -> np.ndarray:
        del train, geometry
        return np.tile(value, (n_test, 1))

    return predict


def _entry(outcome: ResearchOutcome, model_id: str) -> dict[str, str]:
    for item in outcome.sentinel["model_audit"]:
        if item["model_id"] == model_id:
            return item
    raise AssertionError(f"model {model_id} missing from sentinel['model_audit']")


def test_partial_copy_model_is_tripped_by_the_ceiling_check() -> None:
    actual = _fair(N_TEST, seed=7)
    mask: np.ndarray = np.random.default_rng(0).random(N_TEST) < COPY_FRACTION
    predictor = _copying_predictor(actual, mask)
    outcome = run_research(_frame(actual), _config(N_TEST), {"copy": predictor})
    entry = _entry(outcome, "copy")
    assert entry["verdict"] == "SENTINEL_TRIPPED"
    assert "ceiling" in entry["detail"]


def test_fair_constant_model_is_clean_for_20_seeds() -> None:
    exceptions = 0
    predictor = _constant_predictor(FAIR_CONSTANT)
    for seed in range(20):
        actual = _fair(N_FAIR, seed=seed)
        outcome = run_research(_frame(actual), _config(N_FAIR), {"fair": predictor})
        entry = _entry(outcome, "fair")
        assert entry["verdict"] in {"SENTINEL_CLEAN", "SENTINEL_TRIPPED"}
        exceptions += int(entry["verdict"] == "SENTINEL_TRIPPED")
    assert exceptions <= 1


def test_copying_every_answer_is_tripped_and_blocks_promotion() -> None:
    actual = _fair(N_TEST, seed=11)
    mask: np.ndarray = np.ones(N_TEST, dtype=bool)
    predictor = _copying_predictor(actual, mask)
    outcome = run_research(_frame(actual), _config(N_TEST), {"copy_all": predictor})
    entry = _entry(outcome, "copy_all")
    assert entry["verdict"] == "SENTINEL_TRIPPED"
    assert outcome.sentinel["promotion_allowed"] is False
