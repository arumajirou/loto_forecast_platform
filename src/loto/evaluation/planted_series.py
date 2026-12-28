"""Synthetic draws carrying a planted rule (issue 500, spec 020-local-llm-delivery).

``planted_series`` returns a legal history for one of ``RULES`` together with the
true-probability Hit@±1 predictor ``optimal`` and its expected per-slot rate ``ceiling``.
Strength ``0`` is the exact uniform law of the game; strength ``1`` is the strongest form of
the rule. Select games sample the number set with the planted weights and emit it sorted, so
every row stays legal. ``optimal``/``ceiling`` use the per-slot law of those weights: exact for
digit and section games, the weight law itself for select games.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from loto.game.geometry import GameGeometry, geometry_for

__all__ = ["RULES", "PlantedSeries", "planted_series"]

RULES: tuple[str, ...] = ("bias", "lag", "cycle", "shift")

_SPREAD = 3.0
"""Weight added at the peak of a full-strength rule, over the base weight of 1."""

_PERIOD = 7
"""Cycle length, in draws, of the ``cycle`` rule."""


@dataclass(frozen=True)
class PlantedSeries:
    history: pd.DataFrame
    ceiling: float
    optimal: np.ndarray


def _centre(geometry: GameGeometry) -> np.ndarray:
    """Normalised position of each legal value in [-1, 1]."""
    span = max(geometry.value_max - geometry.value_min, 1)
    return 2.0 * np.arange(geometry.universe_size, dtype=float) / span - 1.0


def _weights(
    geometry: GameGeometry,
    rule: str,
    strength: float,
    index: int,
    prev_c: float,
    start: int,
) -> np.ndarray:
    """Planted weight of every legal value for draw ``index``; all ones when strength is 0."""
    centre = _centre(geometry)
    if rule == "bias":
        shape = centre * centre
    elif rule == "lag":
        shape = 1.0 - np.abs(centre - prev_c) / 2.0
    elif rule == "cycle":
        peak = -1.0 + 2.0 * (index % _PERIOD) / _PERIOD
        shape = np.exp(-((centre - peak) ** 2) / 0.18)
    else:
        shape = np.where(index >= start, np.exp(-(centre * centre) / 0.5), 0.0)
    return 1.0 + strength * _SPREAD * shape


def _sample_set(
    rng: np.random.Generator, weights: np.ndarray, offset: int, size: int
) -> np.ndarray:
    """Weighted sample without replacement (Efraimidis-Spirakis), emitted ascending."""
    key = rng.random(weights.size) ** (1.0 / weights)
    chosen = np.argpartition(-key, size - 1)[:size] + offset
    return np.sort(chosen)


def _sample_slots(
    rng: np.random.Generator, geometry: GameGeometry, weights: np.ndarray
) -> np.ndarray:
    """Independent draw of every slot from its own domain under ``weights``."""
    row = np.empty(geometry.positions, dtype=np.int64)
    for slot in range(geometry.positions):
        first = geometry.slot_values(slot)[0] - geometry.value_min
        law = weights[first : first + geometry.slot_width]
        row[slot] = (
            geometry.value_min
            + first
            + int(np.searchsorted(np.cumsum(law / law.sum()), rng.random()))
        )
    return row


def _slot_laws(geometry: GameGeometry, weights: np.ndarray) -> list[np.ndarray]:
    """Per-slot probability law implied by ``weights``."""
    if geometry.family == "select":
        law = weights / weights.sum()
        return [law] * geometry.positions
    laws: list[np.ndarray] = []
    for slot in range(geometry.positions):
        first = geometry.slot_values(slot)[0] - geometry.value_min
        law = weights[first : first + geometry.slot_width]
        laws.append(law / law.sum())
    return laws


def _best_window(law: np.ndarray) -> tuple[int, float]:
    """Index and mass of the densest ±1 window of ``law``."""
    padded = np.concatenate(([0.0], law, [0.0]))
    mass = padded[:-2] + padded[1:-1] + padded[2:]
    return int(np.argmax(mass)), float(mass.max())


def planted_series(game: str, rule: str, strength: float, n_draws: int, seed: int) -> PlantedSeries:
    """Synthetic ``n_draws`` draws of ``game`` carrying ``rule`` at ``strength``."""
    if rule not in RULES:
        raise ValueError(f"rule must be one of {RULES}, got {rule!r}")
    if not 0.0 <= strength <= 1.0:
        raise ValueError(f"strength must be in [0, 1], got {strength!r}")
    if n_draws < 1:
        raise ValueError(f"n_draws must be >= 1, got {n_draws}")
    geometry = geometry_for(game)
    centre = _centre(geometry)
    rng = np.random.default_rng(seed)
    start = n_draws // 2
    values = np.empty((n_draws, geometry.positions), dtype=np.int64)
    optimal = np.empty((n_draws, geometry.positions), dtype=np.int64)
    rates: list[float] = []
    prev_c = 0.0
    for index in range(n_draws):
        weights = _weights(geometry, rule, strength, index, prev_c, start)
        row = (
            _sample_set(rng, weights, geometry.value_min, geometry.positions)
            if geometry.family == "select"
            else _sample_slots(rng, geometry, weights)
        )
        values[index] = row
        prev_c = float(centre[row - geometry.value_min].mean())
        for slot, law in enumerate(_slot_laws(geometry, weights)):
            pick, rate = _best_window(law)
            optimal[index, slot] = geometry.value_min + pick
            rates.append(rate)
    history = pd.DataFrame(
        {
            "draw_no": np.arange(1, n_draws + 1, dtype=np.int64),
            "draw_date": pd.date_range("2020-01-01", periods=n_draws, freq="D"),
            **dict(zip(geometry.column_names(), values.T, strict=True)),
        }
    )
    return PlantedSeries(history=history, ceiling=float(np.mean(rates)), optimal=optimal)
