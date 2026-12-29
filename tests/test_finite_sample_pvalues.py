"""T-5104 (issue 490): p-values are (count + 1) / (B + 1); zero variance is DEGENERATE."""

from __future__ import annotations

import numpy as np
import pytest

from loto.evaluation.multiplicity import paired_bootstrap_p, romano_wolf

BASE = np.array([0.0, 0.1, 0.2, 0.3])
OFFSET = 0.02


def test_paired_bootstrap_p_is_never_zero_for_a_constant_difference() -> None:
    """Case 1: d == -0.5 on every draw, so every bootstrap null is exactly 0.0.

    "less" counts null <= theta (0.0 <= -0.5): zero exceedances. "two-sided" counts
    |null| >= |theta| (0.0 >= 0.5): zero exceedances. Hand calculation gives
    p = (0 + 1) / (200 + 1) for both; the current code returns 0.0.
    """
    a = np.arange(50, dtype=float)
    b = a + 0.5
    less = paired_bootstrap_p(a, b, n_boot=200, seed=1, alternative="less")
    assert less["p_value"] == pytest.approx(1.0 / 201)
    assert less["p_value"] > 0.0
    assert less["delta"] == pytest.approx(-0.5)
    two_sided = paired_bootstrap_p(a, b, n_boot=200, seed=1, alternative="two-sided")
    assert two_sided["p_value"] == pytest.approx(1.0 / 201)
    assert two_sided["p_value"] > 0.0


def test_romano_wolf_excludes_a_zero_variance_difference() -> None:
    """Case 2: the candidate difference is the constant 0.02 on every draw.

    Today sd == 0 is replaced by 1e-12, the statistic explodes and the hypothesis is
    rejected with adjusted p == 0.0. It must instead be DEGENERATE: no decision.
    """
    cand = np.array([BASE - OFFSET])
    result = romano_wolf(cand, BASE, alpha=0.05, n_boot=49, seed=3)
    assert result.rejected == (False,)
    assert result.status == ("DEGENERATE",)
    assert result.raw_p == (1.0,)
    assert result.adjusted_p == (1.0,)


def test_romano_wolf_keeps_judging_a_nondegenerate_candidate() -> None:
    """Case 2: the degenerate candidate is excluded while a real winner is still found."""
    rng = np.random.default_rng(11)
    base = rng.normal(size=80)
    degenerate = base - OFFSET
    better = base - 1.0 + rng.normal(0.0, 0.05, size=80)
    result = romano_wolf(np.vstack([degenerate, better]), base, n_boot=400, seed=5)
    assert result.rejected == (False, True)
    assert result.status == ("DEGENERATE", "OK")
    assert result.raw_p[1] > 0.0
