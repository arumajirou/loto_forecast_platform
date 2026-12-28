"""T-5094 (issue 489): run_research audits every leaderboard model; NOT_CHECKED blocks promotion."""

from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

from loto.game.geometry import GameGeometry, geometry_for
from loto.orchestration.research_v3 import ResearchConfig, run_research

# Fixed pattern of legal mini draws; period 7 keeps today's sentinel controls clean.
PATTERN = np.array(
    [
        [9.0, 10.0, 15.0, 18.0, 23.0],
        [16.0, 19.0, 22.0, 27.0, 31.0],
        [9.0, 16.0, 21.0, 25.0, 27.0],
        [1.0, 6.0, 22.0, 26.0, 29.0],
        [3.0, 9.0, 13.0, 14.0, 31.0],
        [8.0, 15.0, 19.0, 20.0, 29.0],
        [12.0, 21.0, 22.0, 28.0, 30.0],
    ]
)


def _frame(n: int = 40) -> pd.DataFrame:
    cols = geometry_for("mini").column_names()
    rows = [PATTERN[i % len(PATTERN)].tolist() for i in range(n)]
    return pd.DataFrame(rows, columns=cols)


def _config(**kw: Any) -> ResearchConfig:
    base: dict[str, Any] = dict(
        game="mini",
        folds=2,
        test_size=5,
        min_train_size=15,
        holdout_size=0,
        n_boot=200,
        sentinel_repeats=3,
    )
    base.update(kw)
    return ResearchConfig(**base)


def _copying_predictor(train: pd.DataFrame, geometry: GameGeometry, n_test: int) -> np.ndarray:
    """Stateless oracle: holds the generating pattern outside the function."""
    del geometry
    idx = np.arange(len(train), len(train) + n_test) % len(PATTERN)
    return PATTERN[idx]


def test_answer_copying_model_blocks_promotion() -> None:
    out = run_research(_frame(), _config(), {"oracle": _copying_predictor})
    verdicts = {v["model_id"]: v["verdict"] for v in out.sentinel["model_audit"]}
    assert verdicts["oracle"] != "SENTINEL_CLEAN"
    assert out.sentinel["promotion_allowed"] is False


def test_every_audit_verdict_carries_its_model_id() -> None:
    out = run_research(_frame(), _config(), {"oracle": _copying_predictor})
    board_ids = {row["model_id"] for row in out.leaderboard["rows"]}
    audited = [v["model_id"] for v in out.sentinel["model_audit"]]
    assert sorted(audited) == sorted(board_ids)


def test_unaudited_model_is_not_checked_and_blocks_promotion() -> None:
    out = run_research(_frame(), _config(run_sentinel=False), {"oracle": _copying_predictor})
    verdicts = {v["model_id"]: v["verdict"] for v in out.sentinel["model_audit"]}
    assert set(verdicts.values()) == {"NOT_CHECKED"}
    assert out.sentinel["promotion_allowed"] is False
