"""T-5101 (issue 490): research loss is 1 - mean Hit@±1, hashed; comparison is position-modal."""

from __future__ import annotations

import dataclasses
from typing import Any

import numpy as np
import pandas as pd
import pytest

from loto.evaluation.leaderboard import ModelResult, build_leaderboard
from loto.evaluation.protocol import ProtocolMismatch
from loto.game.geometry import geometry_for
from loto.orchestration.research_v3 import (
    PositionPredictor,
    ResearchConfig,
    ResearchOutcome,
    run_research,
)

LOSS_NAME = "per_draw_hit_pm1_loss"
# Cycle of five legal (ascending, distinct) mini rows; every test window and the holdout
# are whole multiples of it, so per-position hit fractions below are exact.
CYCLE: tuple[tuple[int, ...], ...] = (
    (1, 10, 11, 20, 21),
    (2, 11, 12, 21, 22),
    (3, 12, 13, 22, 23),
    (10, 19, 20, 29, 30),
    (11, 20, 21, 30, 31),
)
# Hand calculation over one cycle (per-draw Hit@±1 = position fraction, tau=1):
#   hit_star [2,11,12,21,22]:   hits 1,1,1,0,0        -> loss 0.4;  MAE 3.8
#   mae_trap [3,12,13,22,23]:   hits 0,1,1,0,0        -> loss 0.6;  MAE 3.6
#   position-modal [2,8,16,24,30]: hits .2,.2,.2,.2,.4 -> loss 0.76
HIT_STAR = np.array([2.0, 11.0, 12.0, 21.0, 22.0])
MAE_TRAP = np.array([3.0, 12.0, 13.0, 22.0, 23.0])


def _frame() -> pd.DataFrame:
    cols = geometry_for("mini").column_names()
    rows = [{"draw_no": i + 1, **dict(zip(cols, CYCLE[i % 5], strict=True))} for i in range(140)]
    return pd.DataFrame(rows)


def _cfg() -> ResearchConfig:
    return ResearchConfig(
        game="mini",
        folds=4,
        test_size=10,
        min_train_size=80,
        holdout_size=20,
        n_boot=50,
        sentinel_repeats=3,
        run_sentinel=False,
    )


def _const(value: np.ndarray) -> PositionPredictor:
    def predict(train: pd.DataFrame, geometry: Any, n_test: int) -> np.ndarray:
        del train, geometry
        return np.tile(value, (n_test, 1))

    return predict


def _rows(out: ResearchOutcome) -> list[dict[str, Any]]:
    return [dict(row) for row in out.leaderboard["rows"]]


def test_best_hit_pm1_model_ranks_first_despite_worse_mae() -> None:
    out = run_research(
        _frame(),
        _cfg(),
        predictors={"hit_star": _const(HIT_STAR), "mae_trap": _const(MAE_TRAP)},
    )
    rows = _rows(out)
    by_id = {str(row["model_id"]): row for row in rows}
    assert rows[0]["model_id"] == "hit_star"
    assert float(by_id["hit_star"]["point_estimate"]) == pytest.approx(0.4)
    assert float(by_id["mae_trap"]["point_estimate"]) == pytest.approx(0.6)
    assert int(by_id["hit_star"]["rank"]) < int(by_id["mae_trap"]["rank"])


def test_results_with_different_loss_names_cannot_be_ranked_together() -> None:
    cfg = _cfg()
    new = run_research(_frame(), cfg)
    old = run_research(_frame(), dataclasses.replace(cfg, objective_primary="position_mae"))
    assert new.leaderboard["loss_name"] == LOSS_NAME
    assert new.protocol_hash != old.protocol_hash
    results = [
        ModelResult("hit_star", new.protocol_hash, {}, np.array([0.1, 0.2, 0.3])),
        ModelResult("mae_trap", old.protocol_hash, {}, np.array([0.4, 0.5, 0.6])),
    ]
    with pytest.raises(ProtocolMismatch):
        build_leaderboard(results, baseline_model_id="hit_star", n_boot=10)


def test_best_theoretical_constant_is_the_comparison_model() -> None:
    assert ResearchConfig(game="mini").baseline_model_id == "position-modal"
    out = run_research(_frame(), _cfg())
    baselines = [row for row in _rows(out) if row["notes"] == "baseline"]
    assert len(baselines) == 1
    assert baselines[0]["model_id"] == "position-modal"
    assert float(baselines[0]["point_estimate"]) == pytest.approx(0.76)
