from __future__ import annotations

from enum import StrEnum
from functools import cache

import numpy as np

from loto.game.geometry import GameGeometry


class DecodeObjective(StrEnum):
    """Explicit objective used by probability-aware decoding."""

    MAP = "map"
    WITHIN_TAU = "within_tau"


def validate_positional_probabilities(
    probabilities: np.ndarray, geometry: GameGeometry
) -> np.ndarray:
    raw = np.asarray(probabilities)
    if raw.dtype.kind not in "fiu":
        raise ValueError("probabilities must be real numeric")
    with np.errstate(over="ignore", invalid="ignore"):
        probs = raw.astype(float)
    expected = (geometry.positions, geometry.universe_size)
    if geometry.family == "sections":
        mask = np.array([geometry.candidate_mask(i) for i in range(geometry.positions)])
        if probs.shape == (geometry.positions, geometry.slot_width):
            dense = np.zeros(expected)
            dense[mask] = probs.ravel()
            probs = dense
        elif probs.shape == expected and np.any(probs[~mask] != 0):
            raise ValueError("probability outside section")
    if probs.shape != expected:
        raise ValueError(f"expected {expected}, got {probs.shape}")
    if not np.isfinite(probs).all():
        raise ValueError("probabilities must be finite")
    if np.any(probs < 0):
        raise ValueError("probabilities must be non-negative")
    with np.errstate(over="ignore", invalid="ignore"):
        totals = probs.sum(axis=1)
    if not np.isfinite(totals).all() or np.any(totals <= 0):
        raise ValueError("each positional probability row must have positive mass")
    return probs / totals[:, None]


def build_within_tau_utility(
    probabilities: np.ndarray,
    geometry: GameGeometry,
    *,
    tau: int = 1,
) -> np.ndarray:
    """Expected per-position Hit@±tau utility for every candidate value.

    ``probabilities`` contains positional marginals with shape
    ``(geometry.positions, geometry.universe_size)``. Rows are normalised independently so
    callers may provide probability masses that are proportional rather than exactly summing to
    one, but negative/non-finite/zero-mass rows are rejected.
    """
    if type(tau) is not int or tau < 0:
        raise ValueError("tau must be >= 0")
    probs = validate_positional_probabilities(probabilities, geometry)
    width = geometry.universe_size
    tau = min(tau, width - 1)
    kernel = np.ones(2 * tau + 1, dtype=float)
    return np.vstack([np.convolve(row, kernel, mode="full")[tau : tau + width] for row in probs])


def _decode_increasing_additive(scores: np.ndarray, geometry: GameGeometry) -> list[int]:
    """Maximise an additive score under the strict increasing select-game constraint."""
    matrix = np.asarray(scores, dtype=float)
    expected = (geometry.positions, geometry.universe_size)
    if matrix.shape != expected:
        raise ValueError(f"expected {expected}, got {matrix.shape}")
    if np.isnan(matrix).any() or np.isposinf(matrix).any():
        raise ValueError("scores contain invalid values")

    @cache
    def solve(position: int, previous: int) -> tuple[float, tuple[int, ...]]:
        if position == geometry.positions:
            return 0.0, ()
        remaining = geometry.positions - position - 1
        best_score = -float("inf")
        best_indexes: tuple[int, ...] = ()
        max_index = geometry.universe_size - remaining
        for index in range(previous + 1, max_index):
            tail_score, tail = solve(position + 1, index)
            score = float(matrix[position, index]) + tail_score
            candidate = (index,) + tail
            if score > best_score or (
                score == best_score and (not best_indexes or candidate < best_indexes)
            ):
                best_score = score
                best_indexes = candidate
        return best_score, best_indexes

    score, indexes = solve(0, -1)
    if not np.isfinite(score):
        raise ValueError("no legal outcome with positive probability mass")
    values = [index + geometry.value_min for index in indexes]
    geometry.validate_outcome(values)
    return values


def decode_select_distribution(
    probabilities: np.ndarray,
    geometry: GameGeometry,
    *,
    objective: DecodeObjective | str = DecodeObjective.MAP,
    tau: int = 1,
) -> list[int]:
    """Decode select-game positional marginals under an explicit scientific objective.

    ``MAP`` preserves the existing maximum-log-probability constrained decode.
    ``WITHIN_TAU`` maximises expected positional Hit@±``tau`` while keeping the output legal.
    """
    if geometry.family == "sections":
        probs = validate_positional_probabilities(probabilities, geometry)
        scores = (
            probs
            if DecodeObjective(objective) == DecodeObjective.MAP
            else build_within_tau_utility(probs, geometry, tau=tau)
        )
        domain = np.array(geometry.values)
        result = []
        for i, row in enumerate(scores):
            # Fixed tie break by expected squared error, then numerical order.
            values = np.array(geometry.slot_values(i))
            utilities = row[values - geometry.value_min]
            # Limit tolerance to accumulation noise. Zero never ties a positive MAP.
            eps = 8 * np.finfo(float).eps
            best = values[np.isclose(utilities, utilities.max(), rtol=eps, atol=0)]
            mse = ((best[:, None] - domain) ** 2) @ probs[i]
            result.append(int(best[np.isclose(mse, mse.min(), rtol=eps, atol=0)][0]))
        geometry.validate_outcome(result)
        return result
    if geometry.family != "select":
        raise ValueError("decode_select_distribution requires a select-family geometry")
    resolved = DecodeObjective(objective)
    probs = validate_positional_probabilities(probabilities, geometry)
    if resolved is DecodeObjective.MAP:
        with np.errstate(divide="ignore"):
            scores = np.log(probs)
    else:
        scores = build_within_tau_utility(probs, geometry, tau=tau)
    return _decode_increasing_additive(scores, geometry)


def decode_digit_distribution(
    probabilities: np.ndarray,
    geometry: GameGeometry,
    *,
    objective: DecodeObjective | str = DecodeObjective.MAP,
    tau: int = 1,
) -> list[int]:
    """Decode digit-game positional marginals independently by slot."""
    if geometry.family != "digits":
        raise ValueError("decode_digit_distribution requires a digits-family geometry")
    resolved = DecodeObjective(objective)
    probs = validate_positional_probabilities(probabilities, geometry)
    scores = (
        probs
        if resolved is DecodeObjective.MAP
        else build_within_tau_utility(probs, geometry, tau=tau)
    )
    indexes = np.argmax(scores, axis=1)
    values = [int(index + geometry.value_min) for index in indexes]
    geometry.validate_outcome(values)
    return values


def decode_select_positions(probabilities: np.ndarray, geometry: GameGeometry) -> list[int]:
    """Maximum-score strictly increasing MAP decode for select-game positional marginals.

    This compatibility API intentionally keeps its historical MAP semantics. Use
    :func:`decode_select_distribution` with ``objective=\"within_tau\"`` for Hit@±tau decoding.
    """
    probs = np.asarray(probabilities)
    if geometry.family == "sections":
        return decode_select_distribution(probs, geometry)
    if probs.shape != (geometry.positions, geometry.universe_size):
        # Candidate inclusion distribution: select the top-k candidates. This compatibility path
        # is intentionally left unchanged and is not a positional Hit@±tau decoder.
        if probs.ndim == 2 and probs.shape[0] == 1 and probs.shape[1] == geometry.universe_size:
            if probs.dtype.kind not in "fiu" or not np.isfinite(probs).all() or np.any(probs < 0):
                raise ValueError("invalid candidate mass")
            with np.errstate(over="ignore", invalid="ignore"):
                total = probs.astype(float).sum()
            if not np.isfinite(total) or np.count_nonzero(probs) < geometry.positions:
                raise ValueError("insufficient finite positive candidate mass")
            chosen = np.argsort(-probs[0].astype(float), kind="stable")[:geometry.positions]
            values = sorted((chosen + geometry.value_min).tolist())
            geometry.validate_outcome(values)
            return values
        raise ValueError(
            f"expected {(geometry.positions, geometry.universe_size)}, got {probs.shape}"
        )
    return decode_select_distribution(probs, geometry, objective=DecodeObjective.MAP)


def decode(
    probabilities: np.ndarray, geometry: GameGeometry, point_values: np.ndarray
) -> list[int]:
    if geometry.family == "digits":
        values = [int(x) for x in point_values.tolist()]
        geometry.validate_outcome(values)
        return values
    return decode_select_positions(probabilities, geometry)
