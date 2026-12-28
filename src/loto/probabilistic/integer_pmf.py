"""Integer PMFs from model output, and the numbers that maximise Hit@±1 (spec 011).

Foundation models return quantiles and use the 0.5 quantile as their point forecast. The median
does not maximise Hit@±1; the best number k maximises P(k-1) + P(k) + P(k+1). This module only
changes how a forecast is read. It adds no information about the next draw.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Literal

import numpy as np

from loto.game.geometry import GameGeometry, geometry_for
from loto.probabilistic.decoder import (
    DecodeObjective,
    decode_select_distribution,
    validate_positional_probabilities,
)
from loto.probabilistic.pmf import InvalidProbability, validate_mass

TIE_ATOL = 1e-9
"""Window probabilities (and expected errors) closer than this count as tied."""


def _checked_support(support: np.ndarray) -> np.ndarray:
    values = np.asarray(support)
    if values.ndim != 1 or values.size < 2 or values.dtype.kind not in "iu":
        raise InvalidProbability("support must be a one-dimensional array of at least two integers")
    if np.any(values[1:] <= values[:-1]) or np.any(np.diff(values) != 1):
        raise InvalidProbability("support must be consecutive increasing integers")
    return values.astype(np.int64)  # unsigned input would wrap around in differences


def _checked_quantiles(
    quantiles: np.ndarray, levels: Sequence[float]
) -> tuple[np.ndarray, np.ndarray]:
    probabilities = np.asarray(levels, dtype=float)
    if probabilities.ndim != 1 or probabilities.size == 0:
        raise InvalidProbability("levels must be a non-empty one-dimensional sequence")
    inside = (probabilities > 0.0) & (probabilities < 1.0)  # also false for NaN
    if not inside.all() or np.any(np.diff(probabilities) <= 0.0):
        raise InvalidProbability("levels must be strictly increasing inside (0, 1)")
    values = np.asarray(quantiles, dtype=float)
    if values.ndim != 2 or values.shape[0] == 0 or values.shape[1] != probabilities.size:
        raise InvalidProbability(
            f"expected quantiles (P, {probabilities.size}), got shape {values.shape}"
        )
    if not np.isfinite(values).all():
        raise InvalidProbability("quantiles must be finite")
    if np.any(np.diff(values, axis=1) < 0.0):
        raise InvalidProbability("quantiles decrease along the level axis")
    return values, probabilities


def _cdf(x: np.ndarray, knots: np.ndarray, probabilities: np.ndarray) -> np.ndarray:
    """Piecewise linear CDF at ``x``; equal knots are a jump and count as reached at ``x``."""
    left = np.searchsorted(knots, x, side="right") - 1
    left = np.clip(left, 0, len(knots) - 2)
    width = knots[left + 1] - knots[left]
    share = np.divide(x - knots[left], width, out=np.ones_like(x), where=width > 0.0)
    rise = probabilities[left + 1] - probabilities[left]
    return probabilities[left] + rise * np.clip(share, 0.0, 1.0)


def _edge_crossing(row: np.ndarray, levels: np.ndarray, target: float) -> float:
    """Level at which the piecewise-linear curve through (level, quantile) hits ``target``.

    Beyond the outermost quantiles the curve is extended with the slope of the end
    segment; a flat end that never reaches ``target`` gives ``-inf``/``+inf``.
    """
    index = int(np.searchsorted(row, target, side="left"))
    if index == 0:
        if row[0] == target:
            return float(levels[0])
        slope = (row[1] - row[0]) / (levels[1] - levels[0]) if row.size > 1 else 0.0
        if slope <= 0.0:
            return float(-np.inf)
        return float(levels[0] + (target - row[0]) / slope)
    if index == row.size:
        if row[-1] == target:
            return float(levels[-1])
        slope = (row[-1] - row[-2]) / (levels[-1] - levels[-2]) if row.size > 1 else 0.0
        if slope <= 0.0:
            return float(np.inf)
        return float(levels[-1] + (target - row[-1]) / slope)
    if row[index] == target:
        return float(levels[index])
    width = row[index] - row[index - 1]
    share = (target - row[index - 1]) / width
    return float(levels[index - 1] + share * (levels[index] - levels[index - 1]))


def outside_mass(quantiles: np.ndarray, levels: Sequence[float], support: np.ndarray) -> np.ndarray:
    """Quantile-CDF mass strictly outside the support, shape ``(P, 2)``, float64.

    Column 0 is the mass below ``support[0] - 0.5``, column 1 the mass above
    ``support[-1] + 0.5``. The curve is piecewise linear through the (level, quantile)
    points, extended beyond the outermost quantiles with the slope of the end segment;
    each crossing level is clipped to ``[0, 1]`` before the masses are formed.
    """
    values, probabilities = _checked_quantiles(quantiles, levels)
    numbers = _checked_support(support)
    low, high = numbers[0] - 0.5, numbers[-1] + 0.5
    report = np.empty((values.shape[0], 2), dtype=np.float64)
    for index, row in enumerate(values):
        below = np.clip(_edge_crossing(row, probabilities, low), 0.0, 1.0)
        above = np.clip(_edge_crossing(row, probabilities, high), 0.0, 1.0)
        report[index, 0] = below
        report[index, 1] = 1.0 - above
    return report


def quantiles_to_pmf(
    quantiles: np.ndarray,
    levels: Sequence[float],
    support: np.ndarray,
    *,
    edge_policy: Literal["clip", "renormalise"] = "clip",
) -> np.ndarray:
    """Quantiles (P, Q) to a PMF (P, K) with ``pmf[k] = F(k + 0.5) - F(k - 0.5)``.

    F is linear between the quantiles and reaches 0 and 1 at the edges of the support. Quantiles
    outside the support are clipped to its edge; a row that lies completely outside is an error.
    Decreasing quantiles are an error too: repair them explicitly before calling.

    ``edge_policy="renormalise"`` keeps the whole-row-outside rejection (as a zero inside mass)
    and otherwise divides by the CDF mass inside ``[support[0] - 0.5, support[-1] + 0.5]``; an
    unknown policy raises ``InvalidProbability``.
    """
    if edge_policy not in ("clip", "renormalise"):
        raise InvalidProbability(f"unknown edge_policy {edge_policy!r}")
    numbers = _checked_support(support)
    values, probabilities = _checked_quantiles(quantiles, levels)
    low, high = numbers[0] - 0.5, numbers[-1] + 0.5
    grid = np.concatenate([[0.0], probabilities, [1.0]])
    rows = []
    if edge_policy == "clip":
        outside = ((values < low) | (values > high)).all(axis=1)
        if outside.any():
            position = int(np.flatnonzero(outside)[0]) + 1
            raise InvalidProbability(
                f"position {position}: every quantile is outside [{numbers[0]}, {numbers[-1]}]"
            )
        for row in np.clip(values, low, high):
            inner = _cdf(numbers[:-1] + 0.5, np.concatenate([[low], row, [high]]), grid)
            rows.append(np.diff(np.concatenate([[0.0], inner, [1.0]])))
        return validate_mass(np.maximum(rows, 0.0), classes=numbers.size)
    for index, row in enumerate(values):
        below = np.clip(_edge_crossing(row, probabilities, low), 0.0, 1.0)
        above = 1.0 - np.clip(_edge_crossing(row, probabilities, high), 0.0, 1.0)
        inside = 1.0 - below - above
        if inside <= 0.0:
            position = index + 1
            raise InvalidProbability(
                f"position {position}: no quantile-CDF mass inside [{low}, {high}]"
            )
        clipped = np.clip(row, low, high)
        inner = _cdf(numbers[:-1] + 0.5, np.concatenate([[low], clipped, [high]]), grid)
        rows.append(np.diff(np.concatenate([[0.0], inner, [1.0]])) / inside)
    return validate_mass(np.maximum(rows, 0.0), classes=numbers.size)


def probs_to_pmf(probs: np.ndarray, classes: np.ndarray, support: np.ndarray) -> np.ndarray:
    """Class probabilities (P, C) to a PMF (P, K); classes outside the support are dropped."""
    numbers = _checked_support(support)
    labels = np.asarray(classes)
    if labels.ndim != 1 or labels.dtype.kind not in "iu" or np.unique(labels).size != labels.size:
        raise InvalidProbability("classes must be unique integers")
    labels = labels.astype(np.int64)
    mass = validate_mass(probs, classes=labels.size)
    known = (labels >= numbers[0]) & (labels <= numbers[-1])
    pmf = np.zeros((mass.shape[0], numbers.size))
    pmf[:, labels[known] - numbers[0]] = mass[:, known]
    return validate_mass(pmf)


def hit_pm1_point(pmf: np.ndarray, support: np.ndarray) -> np.ndarray:
    """Per position, the integer that maximises P(k-1) + P(k) + P(k+1).

    Ties go to the smallest expected absolute error, then to the smaller number, as in
    ``theoretical_bounds``.
    """
    numbers = _checked_support(support)
    mass = validate_mass(pmf, classes=numbers.size)
    distance = np.abs(numbers[:, None] - numbers[None, :])
    windows = mass @ (distance <= 1)
    errors = mass @ distance
    tied = windows >= windows.max(axis=1, keepdims=True) - TIE_ATOL
    errors = np.where(tied, errors, np.inf)
    best = errors <= errors.min(axis=1, keepdims=True) + TIE_ATOL
    return numbers[np.argmax(best, axis=1)]


def _possible_numbers(geometry: GameGeometry, index: int) -> np.ndarray:
    """Numbers that can occur at a zero-based position (mini n1: 1-27)."""
    values = np.array(geometry.slot_values(index))
    if geometry.family == "select":
        return values[index : values.size - (geometry.positions - 1 - index)]
    return values


def game_pmf_from_quantiles(
    quantiles: np.ndarray, levels: Sequence[float], game: str
) -> np.ndarray:
    """Quantiles (P, Q) of one draw to a PMF (P, universe_size) over the game's numbers."""
    geometry = geometry_for(game)
    values = np.asarray(quantiles, dtype=float)
    if values.ndim != 2 or values.shape[0] != geometry.positions:
        raise InvalidProbability(
            f"{game}: expected {geometry.positions} rows of quantiles, got shape {values.shape}"
        )
    pmf = np.zeros((geometry.positions, geometry.universe_size))
    for index, row in enumerate(values):
        numbers = _possible_numbers(geometry, index)
        try:
            pmf[index, numbers - geometry.value_min] = quantiles_to_pmf(
                row[None, :], levels, numbers
            )[0]
        except InvalidProbability as exc:
            reason = str(exc).removeprefix("position 1: ")  # one row was passed
            raise InvalidProbability(f"{game} position {index + 1}: {reason}") from exc
    return pmf


def decode_hit_pm1(pmf: np.ndarray, game: str) -> list[int]:
    """The legal outcome with the highest expected Hit@±1 under a PMF (P, universe_size)."""
    geometry = geometry_for(game)
    mass = validate_positional_probabilities(pmf, geometry)
    points = []
    for index, row in enumerate(mass):
        numbers = np.array(geometry.slot_values(index))
        points.append(int(hit_pm1_point(row[None, numbers - geometry.value_min], numbers)[0]))
    if geometry.is_legal(points):
        return points
    # Only select games get here: the best number of two positions is equal or out of order.
    return decode_select_distribution(mass, geometry, objective=DecodeObjective.WITHIN_TAU)
