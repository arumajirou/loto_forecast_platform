"""T-5101 (issue 490): research_v3 ranks by Hit@pm1 loss; loss name hashes into protocol."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from loto.evaluation.hit_pm1 import hit_pm1_matrix
from loto.evaluation.leaderboard import ModelResult, build_leaderboard
from loto.evaluation.protocol import ProtocolMismatch
from loto.game.geometry import geometry_for
from loto.orchestration.research_v3 import (
    ResearchConfig,
    theory_modal_predictor,
)

MINI = geometry_for("mini")
MODAL = np.array([2.0, 8.0, 16.0, 24.0, 30.0])
# CYCLE rows: each row hits exactly one position against the modal constant (2,8,16,24,30)
CYCLE = np.array(
    [
        [2.0, 20.0, 21.0, 26.0, 28.0],
        [11.0, 8.0, 21.0, 26.0, 28.0],
        [11.0, 20.0, 16.0, 26.0, 28.0],
        [11.0, 20.0, 21.0, 24.0, 28.0],
        [11.0, 20.0, 21.0, 30.0, 31.0],
    ]
)


def _cycle_frame() -> pd.DataFrame:
    cols = MINI.column_names()
    return pd.DataFrame(CYCLE, columns=cols)


def test_hit_pm1_loss_ranks_best_hit_model_first() -> None:
    """Case 1: Model with best Hit@pm1 but worse MAE is ranked first."""
    good_hit = ModelResult(
        model_id="good_hit",
        protocol_hash="h1",
        metrics={"hit_pm1": 0.6, "position_mae": 5.0},
        per_draw_loss=np.array([0.4, 0.4]),
    )
    good_mae = ModelResult(
        model_id="good_mae",
        protocol_hash="h1",
        metrics={"hit_pm1": 0.4, "position_mae": 2.0},
        per_draw_loss=np.array([0.6, 0.6]),
    )
    board = build_leaderboard(
        [good_hit, good_mae],
        baseline_model_id="good_hit",
        loss_name="per_draw_hit_pm1_loss",
    )
    rows = sorted(board.rows, key=lambda r: r.rank if r.rank is not None else 999)
    assert rows[0].model_id == "good_hit"
    assert rows[0].point_estimate == pytest.approx(0.4)


def test_different_loss_names_cannot_be_ranked() -> None:
    """Case 2: Results with different loss names raise an error."""
    a = ModelResult(
        model_id="a",
        protocol_hash="h1",
        metrics={"hit_pm1": 1.0},
        per_draw_loss=np.array([0.0, 0.0]),
    )
    b = ModelResult(
        model_id="b",
        protocol_hash="h2",
        metrics={"hit_pm1": 0.0},
        per_draw_loss=np.array([1.0, 1.0]),
    )
    with pytest.raises(ProtocolMismatch):
        build_leaderboard([a, b], baseline_model_id="a", loss_name="loss")


def test_position_modal_is_comparison_model() -> None:
    """Case 3: The position-modal predictor is the default comparison model."""
    config = ResearchConfig(game="mini")
    assert config.baseline_model_id == "position-modal"
    frame = _cycle_frame()
    pred = theory_modal_predictor(frame, MINI, len(CYCLE))
    hits = hit_pm1_matrix(CYCLE, pred, tau=1)
    per_draw = hits.mean(axis=1)
    loss = 1.0 - float(per_draw.mean())
    assert loss == pytest.approx(0.8)
