"""T-5091 (issue 489): the causality audit must not treat missing values as zero."""

from __future__ import annotations

from collections.abc import Sequence

import numpy as np
import pytest

from loto.evaluation.sentinel import audit_feature_causality

SERIES = [0.0] * 20


def _next_value(values: Sequence[float]) -> np.ndarray:
    """A leaking feature: the value of the next draw, NaN on the last row."""
    return np.append(np.asarray(values[1:], dtype=float), np.nan)


def test_future_zero_against_missing_is_a_leak() -> None:
    verdict = audit_feature_causality(_next_value, SERIES, index=10)
    assert verdict.tripped is True
    assert verdict.observed > verdict.tolerance


def test_missing_against_zero_is_a_leak_in_the_other_direction() -> None:
    def builder(values: Sequence[float]) -> np.ndarray:
        fill = np.nan if len(values) > 11 else 0.0
        return np.full((len(values), 1), fill)

    assert audit_feature_causality(builder, SERIES, index=10).tripped is True


def test_missing_on_both_sides_is_not_a_leak() -> None:
    def warmup(values: Sequence[float]) -> np.ndarray:
        result = np.asarray(values, dtype=float).copy()
        result[:15] = np.nan
        return result

    verdict = audit_feature_causality(warmup, SERIES, index=10)
    assert verdict.tripped is False
    assert verdict.observed == 0.0


def test_only_the_leaking_column_is_named() -> None:
    def builder(values: Sequence[float]) -> np.ndarray:
        causal = np.asarray(values, dtype=float)
        return np.column_stack([causal, _next_value(values), causal])

    verdict = audit_feature_causality(builder, SERIES, index=10)
    assert verdict.tripped is True
    assert "leaking_columns=[1]" in verdict.detail


@pytest.mark.parametrize("value", [np.inf, -np.inf])
def test_infinite_values_are_compared_by_value(value: float) -> None:
    def same(values: Sequence[float]) -> np.ndarray:
        return np.full((len(values), 1), value)

    def differs(values: Sequence[float]) -> np.ndarray:
        return np.full((len(values), 1), value if len(values) > 11 else 0.0)

    assert audit_feature_causality(same, SERIES, index=10).tripped is False
    assert audit_feature_causality(differs, SERIES, index=10).tripped is True


def test_changed_number_is_still_a_leak() -> None:
    def total(values: Sequence[float]) -> np.ndarray:
        return np.full((len(values), 1), float(len(values)))

    assert audit_feature_causality(total, SERIES, index=10).tripped is True


def test_column_count_that_depends_on_the_future_is_rejected() -> None:
    def builder(values: Sequence[float]) -> np.ndarray:
        return np.zeros((len(values), 2 if len(values) > 11 else 1))

    with pytest.raises(ValueError, match="column"):
        audit_feature_causality(builder, SERIES, index=10)
