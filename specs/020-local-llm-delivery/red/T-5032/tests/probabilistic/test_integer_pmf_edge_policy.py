"""T-5032 (issue 483): edge_policy for quantiles outside the game range. Synthetic data only."""

from __future__ import annotations

import numpy as np
import pytest

from loto.probabilistic.integer_pmf import (
    hit_pm1_point,
    outside_mass,
    quantiles_to_pmf,
)
from loto.probabilistic.pmf import InvalidProbability

SUPPORT = np.arange(1, 6)
LEVELS = [0.2, 0.5, 0.8]


def test_both_policies_agree_when_quantiles_are_inside() -> None:
    """Case 1: with every quantile inside the range, both policies pick the same numbers."""
    quantiles = np.array([[1.5, 2.5, 3.5], [2.0, 3.0, 4.0]])
    clipped = quantiles_to_pmf(quantiles, LEVELS, SUPPORT, edge_policy="clip")
    renormalised = quantiles_to_pmf(quantiles, LEVELS, SUPPORT, edge_policy="renormalise")
    default = quantiles_to_pmf(quantiles, LEVELS, SUPPORT)
    assert clipped.shape == (2, 5)
    np.testing.assert_array_equal(clipped, default)  # the default stays clip
    np.testing.assert_allclose(clipped, renormalised, rtol=0.0, atol=1e-12)
    np.testing.assert_array_equal(
        hit_pm1_point(clipped, SUPPORT), hit_pm1_point(renormalised, SUPPORT)
    )


def test_renormalise_rejects_zero_inside_mass() -> None:
    """Case 2: a row whose whole quantile curve lies below the range has zero inside mass."""
    quantiles = np.array([[-3.0, -2.0, -1.0]])  # all below the lower edge 0.5
    with pytest.raises(InvalidProbability, match="inside"):
        quantiles_to_pmf(quantiles, LEVELS, SUPPORT, edge_policy="renormalise")


def test_outside_mass_reported_per_position_and_side() -> None:
    """Case 3: mass below the lower edge and above the upper edge, per position."""
    # Row 0: low edge 0.5 crossed between (0.2, -1) and (0.5, 3):
    #   0.2 + 1.5 / (4 / 0.3) = 0.3125.  High edge 5.5 crossed between (0.5, 3)
    #   and (0.8, 7): 0.5 + 2.5 / (4 / 0.3) = 0.6875, so above mass = 1 - 0.6875.
    # Row 1: 1.5, 2.5, 3.5 are all inside [0.5, 5.5], so both sides are 0.
    quantiles = np.array([[-1.0, 3.0, 7.0], [1.5, 2.5, 3.5]])
    report = outside_mass(quantiles, LEVELS, SUPPORT)
    assert report.shape == (2, 2)
    np.testing.assert_allclose(report[0], [0.3125, 0.3125], rtol=0.0, atol=1e-12)
    np.testing.assert_array_equal(report[1], [0.0, 0.0])
