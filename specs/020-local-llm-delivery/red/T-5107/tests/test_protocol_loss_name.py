"""T-5107 (issue 490): the ranking loss name is hashed into the protocol and recorded."""

from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd
import pytest

from loto.evaluation.protocol import ProtocolSpec
from loto.game.geometry import GameGeometry, geometry_for
from loto.orchestration.research_v3 import ResearchConfig, run_research

MINI: GameGeometry = geometry_for("mini")
N_TRAIN: int = 5
N_TEST: int = 20
SHARP_ROWS: int = 8
TRAIN_ROW: np.ndarray = np.array([20.0, 21.0, 22.0, 23.0, 24.0])
ACT: np.ndarray = np.array([10.0, 13.0, 16.0, 19.0, 22.0])
MISS: np.ndarray = ACT + 2.0
FAR: np.ndarray = ACT + 5.0


def _spec(**overrides: Any) -> ProtocolSpec:
    base: dict[str, Any] = dict(
        game=MINI.key,
        family=MINI.family,
        positions=MINI.positions,
        universe_size=MINI.universe_size,
        target_mode="position",
        horizon=1,
        data_version="v1",
        development_rows=N_TEST,
        holdout_rows=0,
        folds=1,
        test_size=N_TEST,
        min_train_size=N_TRAIN,
        objective_primary="hit_pm1",
    )
    base.update(overrides)
    return ProtocolSpec(**base)


def _frame() -> pd.DataFrame:
    rows = np.vstack([np.tile(TRAIN_ROW, (N_TRAIN, 1)), np.tile(ACT, (N_TEST, 1))])
    return pd.DataFrame(rows, columns=MINI.column_names())


def _config() -> ResearchConfig:
    return ResearchConfig(
        game="mini",
        folds=1,
        test_size=N_TEST,
        min_train_size=N_TRAIN,
        gap=0,
        holdout_size=0,
        run_sentinel=False,
        n_boot=50,
    )


def _sharp(train: pd.DataFrame, geometry: GameGeometry, n_test: int) -> np.ndarray:
    """Exact on the first SHARP_ROWS draws, +5 (no hit) on the rest: 0.4 Hit@±1, MAE 3.0."""
    del train, geometry
    pred = np.tile(FAR, (n_test, 1))
    pred[:SHARP_ROWS] = ACT
    return pred


def _smooth(train: pd.DataFrame, geometry: GameGeometry, n_test: int) -> np.ndarray:
    """+2 everywhere: no hit at all, but the smaller MAE of the two."""
    del train, geometry
    return np.tile(MISS, (n_test, 1))


def test_loss_name_defaults_to_empty_text() -> None:
    assert _spec().loss_name == ""


def test_only_loss_name_changes_the_hash() -> None:
    a = _spec(loss_name="per_draw_hit_pm1_loss")
    b = _spec(loss_name="mae")
    assert a.hash != b.hash
    assert a.canonical()["loss_name"] == "per_draw_hit_pm1_loss"


def test_run_research_records_hit_pm1_loss_and_objective() -> None:
    out = run_research(_frame(), _config(), {"sharp_hit": _sharp, "smooth_miss": _smooth})
    assert out.protocol["loss_name"] == "per_draw_hit_pm1_loss"
    assert out.protocol["objective_primary"] == "hit_pm1"


def test_ranking_follows_hit_pm1_not_mae() -> None:
    out = run_research(_frame(), _config(), {"sharp_hit": _sharp, "smooth_miss": _smooth})
    rows = {row["model_id"]: row for row in out.leaderboard["rows"]}
    assert out.leaderboard["rows"][0]["model_id"] == "sharp_hit"
    # hand calculation: sharp hits 8/20 draws -> loss 1 - 8/20; smooth hits none -> loss 1.
    assert rows["sharp_hit"]["point_estimate"] == pytest.approx(1 - SHARP_ROWS / N_TEST)
    assert rows["smooth_miss"]["point_estimate"] == pytest.approx(1.0)
    # MAE is worse for the winner: 12 draws off by 5 -> 12*5/20 = 3.0 vs 2.0.
    assert rows["sharp_hit"]["metric_position_mae"] == pytest.approx(3.0)
    assert rows["smooth_miss"]["metric_position_mae"] == pytest.approx(2.0)
