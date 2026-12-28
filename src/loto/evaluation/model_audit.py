"""T-5093 (issue 489): history-replacement audit for one (train, geometry, n_test) forecaster."""

from __future__ import annotations

import math
from collections.abc import Callable

import numpy as np
import pandas as pd

from loto.combinatorics.estimate import uniform_outcomes
from loto.evaluation.theory_general import theoretical_bounds
from loto.game.geometry import GameGeometry

PositionPredictor = Callable[[pd.DataFrame, GameGeometry, int], np.ndarray]


def _broadcast(pred: np.ndarray, n_test: int, positions: int) -> np.ndarray:
    """Materialise model output as ``(n_test, positions)``; ``(n_test, 1)`` broadcasts."""
    return np.broadcast_to(np.asarray(pred, dtype=float), (n_test, positions))


def _rate(pred: np.ndarray, actual: np.ndarray, tau: int) -> float:
    """Fraction of cells with ``|pred - actual| <= tau``."""
    return float(np.count_nonzero(np.abs(pred - actual) <= tau) / pred.size)


def _best_constant_rate(actual: np.ndarray, tau: int) -> float:
    """Within-tau rate of the best per-position constant on ``actual``."""
    hits = 0
    for j in range(actual.shape[1]):
        col = actual[:, j]
        hits += max(int(np.count_nonzero(np.abs(col - v) <= tau)) for v in col)
    return hits / actual.size


def audit_forecaster(
    model: PositionPredictor,
    history: pd.DataFrame,
    geometry: GameGeometry,
    n_test: int,
    tau: int = 1,
    seed: int = 0,
) -> dict[str, object]:
    total = len(history)
    if n_test < 1 or n_test >= total:
        raise ValueError(f"n_test must satisfy 1 <= n_test < {total}, got {n_test}")

    positions = geometry.positions
    n_cells = n_test * positions
    actual = history.iloc[total - n_test :].to_numpy(dtype=float)
    prediction = _broadcast(model(history, geometry, n_test), n_test, positions)
    within_tau_rate = _rate(prediction, actual, tau)
    ceiling = float(theoretical_bounds(geometry, tau=tau).within_tau_ceiling)

    tampered = history.copy()
    tampered.iloc[total - n_test :] = tampered.iloc[total - n_test :].to_numpy(dtype=float) + 1.0
    moved = _broadcast(model(tampered, geometry, n_test), n_test, positions)
    tampering: dict[str, object] = {"tripped": bool(not np.array_equal(prediction, moved))}

    regen = pd.DataFrame(
        uniform_outcomes(geometry.key, n_samples=total, seed=seed),
        columns=geometry.column_names(),
    )
    regen_pred = _broadcast(model(regen, geometry, n_test), n_test, positions)
    regen_actual = regen.iloc[total - n_test :].to_numpy(dtype=float)
    model_rate = _rate(regen_pred, regen_actual, tau)
    constant_rate = _best_constant_rate(regen_actual, tau)
    margin = 3.0 * math.sqrt(model_rate * (1.0 - model_rate) / n_cells)
    constant: dict[str, object] = {
        "tripped": bool(model_rate > constant_rate + margin),
        "model_rate": model_rate,
        "constant_rate": constant_rate,
        "margin": margin,
    }

    ceiling_margin = 3.0 * math.sqrt(ceiling * (1.0 - ceiling) / n_cells)
    ceiling_check: dict[str, object] = {"tripped": bool(within_tau_rate > ceiling + ceiling_margin)}

    checks: dict[str, object] = {
        "tampering": tampering,
        "constant": constant,
        "ceiling": ceiling_check,
    }
    tripped = bool(tampering["tripped"] or constant["tripped"] or ceiling_check["tripped"])
    return {
        "prediction": prediction,
        "within_tau_rate": within_tau_rate,
        "ceiling": ceiling,
        "tripped": tripped,
        "checks": checks,
    }
