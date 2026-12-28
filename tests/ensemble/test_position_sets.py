"""T-5142 (issue 494): per-position coverage and set size of position prediction sets."""

from __future__ import annotations

import numpy as np
import pytest
from loto.ensemble.position_sets import position_sets

from loto.game.geometry import geometry_for

MINI = geometry_for("mini")  # 5 positions, numbers 1..31
POSITIONS = MINI.positions
UNIVERSE = MINI.universe_size
VMIN = MINI.value_min
ALPHA = 0.1
TEMPLATE = np.array([2.0 * (UNIVERSE - k) / (UNIVERSE * (UNIVERSE + 1)) for k in range(UNIVERSE)])
# TEMPLATE is strictly decreasing and sums to 1, so number index j has rank j and the
# true number of a row whose rank is r is VMIN + r.


def _pmf(n: int) -> np.ndarray:
    """(n, POSITIONS, UNIVERSE) pmf with the TEMPLATE rows on every position."""
    rows = np.empty((n, POSITIONS, UNIVERSE))
    rows[:] = TEMPLATE
    return rows


def test_per_position_coverage_matches_target_and_reports_sizes() -> None:
    cal_ranks = np.array([10] * 92 + [30] * 8)
    test_ranks = np.array([10] * 900 + [30] * 100)
    cal_actual = np.stack([np.full(POSITIONS, VMIN + r) for r in cal_ranks])
    test_actual = np.stack([np.full(POSITIONS, VMIN + r) for r in test_ranks])
    result = position_sets(
        cal_actual, _pmf(cal_ranks.size), test_actual, _pmf(test_ranks.size), alpha=ALPHA
    )

    # Hand calculation: level = ceil(101 * 0.9) / 100 = 0.91; on the 100 sorted
    # calibration scores (92 tens then 8 thirties) the "higher" order statistic at
    # virtual index ceil(0.91 * 99) = 91 is 10. The set is the 11 numbers of rank
    # <= 10; the 900 test rows of rank 10 are covered, the 100 rows of rank 30 are
    # not, so per-position coverage is exactly 900/1000 = the 0.9 target.
    assert set(result) == {"coverage", "mean_size", "quantile", "target"}
    assert result["target"] == pytest.approx(0.9)
    np.testing.assert_allclose(result["coverage"], np.full(POSITIONS, 0.9), atol=1e-12)
    np.testing.assert_allclose(result["mean_size"], np.full(POSITIONS, 11.0))
    np.testing.assert_array_equal(result["quantile"], np.full(POSITIONS, 10))

    with pytest.raises(ValueError, match="alpha"):
        position_sets(
            cal_actual, _pmf(cal_ranks.size), test_actual, _pmf(test_ranks.size), alpha=0.0
        )
    with pytest.raises(ValueError, match="shape"):
        position_sets(cal_actual, _pmf(cal_ranks.size), test_actual[:-1], _pmf(test_ranks.size))
