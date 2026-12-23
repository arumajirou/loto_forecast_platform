from __future__ import annotations

from enum import StrEnum
from functools import cache

import numpy as np

from loto.game.geometry import GameGeometry
from loto.probabilistic.pmf import InvalidProbability, validate_mass


class DecodeObjective(StrEnum):
    """Explicit objective used by probability-aware decoding."""

    MAP = "map"
    WITHIN_TAU = "within_tau"
    DIRECT_UTILITY = "direct_within_tau_utility"


def validate_positional_probabilities(
    probabilities: np.ndarray, geometry: GameGeometry
) -> np.ndarray:
    raw = np.asarray(probabilities)
    if raw.dtype.kind not in "fiu":
        raise InvalidProbability("probabilities must be real numeric")
    expected = (geometry.positions, geometry.universe_size)
    if geometry.family == "sections":
        mask = np.array([geometry.candidate_mask(i) for i in range(geometry.positions)])
        if raw.shape == (geometry.positions, geometry.slot_width):
            dense = np.zeros(expected, dtype=raw.dtype)
            dense[mask] = raw.ravel()
            raw = dense
        elif raw.shape == expected and np.any(raw[~mask] != 0):
            raise InvalidProbability("probability outside section")
    return validate_mass(raw, rank=2, classes=geometry.universe_size, positions=geometry.positions)


def _validate_direct_utility_surface(scores: np.ndarray, geometry: GameGeometry) -> np.ndarray:
    """Validate a direct within-tau utility surface ``q(c) = P(|Y-c|<=tau)``.

    Unlike a positional PMF, each row of ``q`` is a set of independent per-candidate
    probabilities and is not required (or expected) to sum to 1 across candidates, so this
    validator never renormalises rows the way :func:`validate_positional_probabilities` does,
    because doing so would silently relabel a per-candidate utility surface as a categorical
    distribution it is not.
    """
    values = np.asarray(scores, dtype=float)
    expected = (geometry.positions, geometry.universe_size)
    if values.shape != expected:
        raise ValueError(f"expected {expected}, got {values.shape}")
    if not np.isfinite(values).all():
        raise ValueError("utility scores must be finite")
    if np.any(values < 0) or np.any(values > 1):
        raise ValueError("utility scores must lie within [0, 1]")
    if np.any(values.max(axis=1) <= 0):
        raise ValueError("each positional utility row must have a positive usable score")
    return values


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
    if isinstance(tau, bool) or not isinstance(tau, (int, np.integer)) or tau < 0:
        raise ValueError("tau must be >= 0 and an integer")
    probs = validate_positional_probabilities(probabilities, geometry)
    tau = min(int(tau), geometry.universe_size - 1)
    indexes = np.arange(geometry.universe_size)
    mask = np.abs(indexes[:, None] - indexes[None, :]) <= tau
    return probs @ mask.T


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
    ``DIRECT_UTILITY`` consumes a surface that is already ``q(c) = P(|Y-c|<=tau)`` per candidate
    and scores it as-is, because convolving it again would apply the within-tau window twice.
    Section games break ties by expected squared error under a PMF, which such a surface does not
    provide, so they reject ``DIRECT_UTILITY``.
    """
    if geometry.family == "sections":
        if DecodeObjective(objective) is DecodeObjective.DIRECT_UTILITY:
            raise ValueError("direct utility decoding is not supported for sections geometry")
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
    if resolved is DecodeObjective.DIRECT_UTILITY:
        surface = _validate_direct_utility_surface(probabilities, geometry)
        return _decode_increasing_additive(surface, geometry)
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
    """Decode digit-game positional marginals independently by slot.

    ``DIRECT_UTILITY`` treats ``probabilities`` as an already computed ``q(c) = P(|Y-c|<=tau)``
    surface and takes its argmax directly, without convolving it again.
    """
    if geometry.family != "digits":
        raise ValueError("decode_digit_distribution requires a digits-family geometry")
    resolved = DecodeObjective(objective)
    if resolved is DecodeObjective.DIRECT_UTILITY:
        scores = _validate_direct_utility_surface(probabilities, geometry)
    else:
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
            probs = validate_mass(probs, rank=2, classes=geometry.universe_size, positions=1)
            if np.count_nonzero(probs[0]) < geometry.positions:
                raise InvalidProbability("insufficient positive candidate mass")
            chosen = np.argsort(-probs[0], kind="stable")[: geometry.positions]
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
