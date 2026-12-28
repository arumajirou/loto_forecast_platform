"""T-5031 (issue #483): QuantileForecast is a frozen, fully validated record."""

from __future__ import annotations

from collections.abc import Mapping

import numpy as np
import pytest
from loto.probabilistic.quantile_forecast import QuantileForecast

from loto.probabilistic.pmf import InvalidProbability

REVISION = "0123456789abcdef0123456789abcdef01234567"  # exactly 40 hex chars
GAME = "mini"


def _forecast(
    quantiles: np.ndarray,
    levels: tuple[float, ...] = (0.1, 0.5, 0.9),
    revision: str = REVISION,
) -> QuantileForecast:
    settings: Mapping[str, object] = {"cross_learning": False}
    return QuantileForecast(
        game=GAME,
        quantiles=quantiles,
        levels=levels,
        model_id="chronos-3",
        revision=revision,
        inference_settings=settings,
    )


def test_crossing_quantiles_are_rejected() -> None:
    with pytest.raises(InvalidProbability):
        _forecast(np.array([[3.0, 2.0, 1.0], [1.0, 2.0, 3.0]]))


def test_non_finite_quantiles_are_rejected() -> None:
    with pytest.raises(InvalidProbability):
        _forecast(np.array([[np.nan, 2.0, 3.0], [1.0, 2.0, 3.0]]))
    with pytest.raises(InvalidProbability):
        _forecast(np.array([[np.inf, 2.0, 3.0], [1.0, 2.0, 3.0]]))


def test_level_count_mismatch_is_rejected() -> None:
    with pytest.raises(InvalidProbability):
        _forecast(np.array([[1.0, 2.0, 3.0], [4.0, 5.0, 6.0]]), levels=(0.1, 0.5))


def test_revision_must_be_40_hex_characters() -> None:
    good = np.array([[1.0, 2.0, 3.0], [4.0, 5.0, 6.0]])
    assert _forecast(good).revision == REVISION
    with pytest.raises(InvalidProbability):
        _forecast(good, revision="abc" * 13)  # 39 chars
    with pytest.raises(InvalidProbability):
        _forecast(good, revision="0" * 41)  # 41 chars
    with pytest.raises(InvalidProbability):
        _forecast(good, revision="z" * 40)  # not hex


def test_quantiles_stay_fractional() -> None:
    quantiles = np.array([[1.5, 2.7, 3.25], [4.5, 5.25, 6.0]])
    forecast = _forecast(quantiles)
    assert forecast.quantiles.dtype.kind == "f"
    np.testing.assert_array_equal(forecast.quantiles, quantiles)
