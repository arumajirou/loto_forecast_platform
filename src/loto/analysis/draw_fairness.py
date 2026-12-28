"""Fairness tests on unordered draws with a Monte Carlo null (T-5121).

Each statistic is compared against ``n_sim`` fair replicates drawn from
``np.random.default_rng(seed)``; the p-value is ``(count + 1) / (n_sim + 1)``
with an upper-tail exceedance count. This module only returns p-values.
"""

from __future__ import annotations

import numpy as np

KEYS: tuple[str, ...] = ("counts", "pairs", "overlap", "adjacency")


def _fair_draws(rng: np.random.Generator, n_draws: int, n_numbers: int, n_picks: int) -> np.ndarray:
    """Sample fair unordered draws (without replacement) of shape (n_draws, n_picks)."""
    rows = np.empty((n_draws, n_picks), dtype=np.int64)
    for index in range(n_draws):
        seen: set[int] = set()
        while len(seen) < n_picks:
            seen.add(int(rng.integers(n_numbers)))
        rows[index] = sorted(seen)
    return rows + 1


def _counts_statistic(draws: np.ndarray, n_numbers: int, expected: float) -> float:
    counts = np.bincount(draws.ravel(), minlength=n_numbers + 1)[1:]
    return float(np.sum((counts - expected) ** 2 / expected))


def _pair_statistic(draws: np.ndarray, n_numbers: int) -> float:
    n_draws, n_picks = draws.shape
    if n_picks < 2 or n_numbers < 2:
        return 0.0
    ordered = np.sort(draws, axis=1)
    left, right = np.triu_indices(n_picks, k=1)
    code = (ordered[:, left] - 1) * n_numbers + (ordered[:, right] - 1)
    freq = np.bincount(code.ravel(), minlength=n_numbers * n_numbers)
    rows, cols = np.triu_indices(n_numbers, k=1)
    expected = n_draws * n_picks * (n_picks - 1) / (n_numbers * (n_numbers - 1))
    return float(np.max(np.abs(freq[rows * n_numbers + cols] - expected)))


def _overlap_statistic(draws: np.ndarray, n_numbers: int) -> float:
    n_draws = draws.shape[0]
    lag_limit = min(10, n_draws - 1)
    if lag_limit < 1:
        return 0.0
    present = np.zeros((n_draws, n_numbers), dtype=bool)
    present[np.arange(n_draws)[:, None], draws - 1] = True
    best = 0
    for lag in range(1, lag_limit + 1):
        shared = (present[: n_draws - lag] & present[lag:]).sum(axis=1)
        best = max(best, int(shared.max()))
    return float(best)


def _adjacency_statistic(draws: np.ndarray, n_numbers: int) -> float:
    n_draws, n_picks = draws.shape
    total = int(np.sum(np.diff(np.sort(draws, axis=1), axis=1) == 1))
    expected = n_draws * n_picks * (n_picks - 1) / n_numbers
    return float(abs(total - expected))


def _section_statistic(draws: np.ndarray, section: int, width: int, expected: float) -> float:
    low = section * width + 1
    high = (section + 1) * width
    counts = np.bincount(draws.ravel(), minlength=high + 1)[low : high + 1]
    return float(np.sum((counts - expected) ** 2 / expected))


def _digit_statistic(digits: np.ndarray, position: int, expected: float) -> float:
    counts = np.bincount(digits[:, position], minlength=10)
    return float(np.sum((counts - expected) ** 2 / expected))


def _p_value(count: int, n_sim: int) -> float:
    return (count + 1) / (n_sim + 1)


def fairness_p_values(
    draws: np.ndarray, n_numbers: int, n_picks: int, *, n_sim: int = 99, seed: int = 0
) -> dict[str, float]:
    """Upper-tail Monte Carlo p-values for counts, pairs, overlap and adjacency."""
    draws = np.asarray(draws)
    n_draws = int(draws.shape[0])
    expected = n_draws * n_picks / n_numbers
    observed = {
        "counts": _counts_statistic(draws, n_numbers, expected),
        "pairs": _pair_statistic(draws, n_numbers),
        "overlap": _overlap_statistic(draws, n_numbers),
        "adjacency": _adjacency_statistic(draws, n_numbers),
    }
    rng = np.random.default_rng(seed)
    exceedances: dict[str, int] = dict.fromkeys(KEYS, 0)
    for _ in range(n_sim):
        null = _fair_draws(rng, n_draws, n_numbers, n_picks)
        stats = {
            "counts": _counts_statistic(null, n_numbers, expected),
            "pairs": _pair_statistic(null, n_numbers),
            "overlap": _overlap_statistic(null, n_numbers),
            "adjacency": _adjacency_statistic(null, n_numbers),
        }
        for key in KEYS:
            exceedances[key] += stats[key] >= observed[key]
    return {key: _p_value(exceedances[key], n_sim) for key in KEYS}


def section_p_values(
    draws: np.ndarray,
    n_numbers: int,
    n_sections: int,
    *,
    n_sim: int = 99,
    seed: int = 0,
) -> list[float]:
    """Per-section chi-square p-values over equal-width blocks of consecutive numbers."""
    draws = np.asarray(draws)
    n_draws = int(draws.shape[0])
    n_picks = int(draws.shape[1])
    width = n_numbers // n_sections
    expected = n_draws * n_picks / n_numbers
    observed = [
        _section_statistic(draws, section, width, expected) for section in range(n_sections)
    ]
    rng = np.random.default_rng(seed)
    exceedances = [0] * n_sections
    for _ in range(n_sim):
        null = _fair_draws(rng, n_draws, n_numbers, n_picks)
        for section in range(n_sections):
            statistic = _section_statistic(null, section, width, expected)
            exceedances[section] += statistic >= observed[section]
    return [_p_value(count, n_sim) for count in exceedances]


def digit_p_values(
    digits: np.ndarray, n_positions: int, *, n_sim: int = 99, seed: int = 0
) -> list[float]:
    """Per-position uniformity p-values for digit values 0..9."""
    digits = np.asarray(digits)
    n_draws = int(digits.shape[0])
    expected = n_draws / 10
    observed = [_digit_statistic(digits, position, expected) for position in range(n_positions)]
    rng = np.random.default_rng(seed)
    exceedances = [0] * n_positions
    for _ in range(n_sim):
        null = rng.integers(0, 10, size=digits.shape)
        for position in range(n_positions):
            statistic = _digit_statistic(null, position, expected)
            exceedances[position] += statistic >= observed[position]
    return [_p_value(count, n_sim) for count in exceedances]
