"""Control series without time dependence, for spec 013 (negative controls).

``time_shuffled`` keeps the drawn numbers and destroys their order in time. ``uniform_random``
replaces them with draws from the exact uniform law. Both keep ``draw_no`` and ``draw_date`` so a
model runs on them exactly as it runs on real data.

Only index and position columns are accepted. Whether bonus or exogenous columns should move with
the draw or stay with the date is undecided, so they are rejected instead of guessed.
"""

from __future__ import annotations

import hashlib

import numpy as np
import pandas as pd

from loto.combinatorics.estimate import uniform_outcomes
from loto.evaluation.raw_baselines import geometry_for_logical_game

__all__ = ["INDEX_COLUMNS", "time_shuffled", "uniform_random", "validate_history"]

INDEX_COLUMNS = ("draw_no", "draw_date")


def _position_columns(history: pd.DataFrame) -> list[str]:
    """Position columns of a frame whose game is not given: exactly n1..nk or d1..dk."""
    missing = [name for name in INDEX_COLUMNS if name not in history.columns]
    if missing:
        raise ValueError(f"history lacks columns {missing}")
    columns = [str(name) for name in history.columns if name not in INDEX_COLUMNS]
    count = len(columns)
    layouts = [{f"{prefix}{i}" for i in range(1, count + 1)} for prefix in ("n", "d")]
    if count == 0 or len(set(columns)) != count or set(columns) not in layouts:
        raise ValueError(f"history must hold only index and position columns, got {columns}")
    return columns


def _validate_index_and_values(history: pd.DataFrame, columns: list[str]) -> None:
    if history.empty:
        raise ValueError("history is empty")
    if history["draw_date"].isna().any():
        raise ValueError("draw_date contains missing values")
    draw_no = history["draw_no"].to_numpy(dtype=float)
    if not np.isfinite(draw_no).all() or np.any(np.diff(draw_no) <= 0):
        raise ValueError("draw_no must be finite and strictly increasing")
    values = history[columns].to_numpy(dtype=float)
    if not np.isfinite(values).all() or np.any(values != np.rint(values)):
        raise ValueError("position columns must hold finite integers")


def validate_history(history: pd.DataFrame, game: str) -> list[str]:
    """Check a history for ``game`` and return its position columns in slot order."""
    geometry = geometry_for_logical_game(game)
    columns = geometry.column_names()
    if sorted(_position_columns(history)) != sorted(columns):
        raise ValueError(f"{game}: position columns must be {columns}")
    _validate_index_and_values(history, columns)
    for row in history[columns].to_numpy(dtype=float).astype(np.int64).tolist():
        geometry.validate_outcome(row)
    return columns


def time_shuffled(history: pd.DataFrame, seed: int) -> pd.DataFrame:
    """Permute whole draws; ``draw_no`` and ``draw_date`` keep their original order."""
    columns = _position_columns(history)
    _validate_index_and_values(history, columns)
    order = np.random.default_rng(seed).permutation(len(history))
    shuffled = history.copy(deep=True)
    shuffled[columns] = history[columns].to_numpy()[order]
    return shuffled


def uniform_random(history: pd.DataFrame, game: str, seed: int) -> pd.DataFrame:
    """Replace every draw with an independent draw from the exact uniform law of ``game``."""
    columns = validate_history(history, game)
    key = geometry_for_logical_game(game).key
    # Games with the same value range would otherwise share one random stream per seed.
    digest = hashlib.sha256(f"uniform_random|{key}|{seed}".encode()).digest()
    draws = uniform_outcomes(
        key, n_samples=len(history), seed=int.from_bytes(digest[:8], "big", signed=False)
    )
    control = history.copy(deep=True)
    control[columns] = draws
    return control
