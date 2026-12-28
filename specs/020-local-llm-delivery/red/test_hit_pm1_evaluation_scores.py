"""T-5002 (issue 480): evaluation scorers use the shared integer rule for hits only."""

from __future__ import annotations

import numpy as np
import pytest

from loto.evaluation.accuracy_v2 import draw_clustered_hit_at_1_scores
from loto.evaluation.metrics_general import positional_metrics
from loto.game.geometry import geometry_for

MINI = geometry_for("mini")
ACTUAL = np.array([[1, 8, 15, 22, 31], [2, 9, 16, 23, 30]], dtype=float)
CENTER = np.array([[2, 9, 16, 23, 30]] * 2, dtype=float)


def test_draw_scores_do_not_change_when_a_forecast_is_fractional() -> None:
    whole = draw_clustered_hit_at_1_scores(ACTUAL, CENTER)
    np.testing.assert_array_equal(whole, [1.0, 1.0])
    np.testing.assert_array_equal(draw_clustered_hit_at_1_scores(ACTUAL, CENTER + 0.3), whole)
    np.testing.assert_array_equal(draw_clustered_hit_at_1_scores(ACTUAL, CENTER - 0.3), whole)


def test_draw_scores_round_every_seed_before_averaging() -> None:
    seeds = np.stack([CENTER + 0.3, CENTER + 5.0])
    np.testing.assert_array_equal(draw_clustered_hit_at_1_scores(ACTUAL, seeds), [0.5, 0.5])


def test_draw_scores_round_half_up() -> None:
    actual = np.full((1, 5), 4.0)
    predicted = np.full((1, 5), 2.5)  # half-up 3 hits 4; half-even 2 would miss
    np.testing.assert_array_equal(draw_clustered_hit_at_1_scores(actual, predicted), [1.0])


def test_positional_hits_use_integers_and_errors_use_raw_values() -> None:
    whole = positional_metrics(ACTUAL, CENTER, MINI)
    moved = positional_metrics(ACTUAL, CENTER + 0.3, MINI)
    hit_keys = [key for key in whole if "within_1" in key]
    assert len(hit_keys) == 5 + MINI.positions
    assert {key: moved[key] for key in hit_keys} == {key: whole[key] for key in hit_keys}
    assert whole["row_within_1"] == 1.0

    error = np.abs(CENTER + 0.3 - ACTUAL)
    assert moved["position_mae"] == pytest.approx(error.mean())
    assert moved["position_mse"] == pytest.approx((error**2).mean())
    assert moved["position_mae"] != pytest.approx(whole["position_mae"])


def test_positional_hits_keep_the_requested_tolerance() -> None:
    metrics = positional_metrics(ACTUAL, CENTER + 2.3, MINI, tau=2)
    assert metrics["element_within_2"] == pytest.approx(0.6)


def test_exact_rate_still_compares_raw_values() -> None:
    assert positional_metrics(ACTUAL, ACTUAL, MINI)["exact_position_rate"] == 1.0
    assert positional_metrics(ACTUAL, ACTUAL + 0.3, MINI)["exact_position_rate"] == 0.0
