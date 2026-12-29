"""T-5093 (issue 489): audit one (train, geometry, n_test) forecaster by replacing its history."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest
from loto.evaluation.model_audit import audit_forecaster

from loto.combinatorics.estimate import uniform_outcomes
from loto.evaluation.theory_general import theoretical_bounds
from loto.game.geometry import GameGeometry, geometry_for

MINI = geometry_for("mini")
N_ROWS = 60
N_TEST = 5
TAU = 1
SEED = 7


def _history(seed: int) -> pd.DataFrame:
    draws = uniform_outcomes("mini", n_samples=N_ROWS, seed=seed)
    return pd.DataFrame(draws, columns=MINI.column_names())


def _clean_constant_forecaster(
    frame: pd.DataFrame, geometry: GameGeometry, n_test: int
) -> np.ndarray:
    del geometry
    centre = float(np.median(frame.iloc[:-n_test].to_numpy(dtype=float)))
    return np.full((n_test, MINI.positions), centre)


def test_changing_only_test_segment_values_leaves_the_forecast_unchanged() -> None:
    history = _history(SEED)
    tampered = history.copy()
    tampered.iloc[-N_TEST:, 0] = tampered.iloc[-N_TEST:, 0].to_numpy(dtype=float) + 3.0
    base = audit_forecaster(_clean_constant_forecaster, history, MINI, N_TEST, TAU, SEED)
    moved = audit_forecaster(_clean_constant_forecaster, tampered, MINI, N_TEST, TAU, SEED)
    assert base["prediction"].shape == (N_TEST, MINI.positions)
    np.testing.assert_array_equal(base["prediction"], moved["prediction"])
    assert base["checks"]["tampering"]["tripped"] is False
    assert moved["checks"]["tampering"]["tripped"] is False


def test_regenerated_random_series_does_not_flag_a_clean_forecaster() -> None:
    history = _history(SEED)
    report = audit_forecaster(_clean_constant_forecaster, history, MINI, N_TEST, TAU, SEED)
    check = report["checks"]["constant"]
    assert check["tripped"] is False
    assert check["model_rate"] <= check["constant_rate"] + check["margin"]
    assert check["margin"] > 0.0


def test_closure_holding_the_real_answers_is_caught_by_the_ceiling() -> None:
    history = _history(SEED)
    answers = history.iloc[-N_TEST:].to_numpy(dtype=float)

    def copy_forecaster(frame: pd.DataFrame, geometry: GameGeometry, n_test: int) -> np.ndarray:
        del frame, geometry, n_test
        return answers

    report = audit_forecaster(copy_forecaster, history, MINI, N_TEST, TAU, SEED)
    ceiling = theoretical_bounds(MINI, tau=TAU).within_tau_ceiling
    assert report["within_tau_rate"] == pytest.approx(1.0)
    assert report["ceiling"] == pytest.approx(ceiling)
    assert report["checks"]["ceiling"]["tripped"] is True
    assert report["tripped"] is True
