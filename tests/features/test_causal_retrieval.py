from __future__ import annotations

import numpy as np
import pytest

from loto.features.causal_retrieval import FoldWindowRetrieval
from loto.features.registry import FeatureRegistry


def fit(values: np.ndarray) -> FoldWindowRetrieval:
    return FoldWindowRetrieval.fit(
        values,
        series_id="mini/n1/raw",
        fold_id="fold-1",
        train_end=12,
        window=2,
        neighbors=2,
    )


def query(model: FoldWindowRetrieval, values: np.ndarray, target: int = 12):
    return model.query(
        values,
        series_id="mini/n1/raw",
        fold_id="fold-1",
        target_index=target,
    )


def test_retrieval_known_neighbors_and_successors() -> None:
    values = np.array([1, 2, 7, 1, 2, 9, 8, 8, 8, 8, 1, 2])
    result = query(fit(values), values)
    assert result.successor_indices == (2, 5)
    assert result.distances == (0.0, 0.0)
    assert result.features["retrieval_next_mean"] == 8.0
    assert result.features["retrieval_next_std"] == 1.0
    assert result.features["retrieval_next_median"] == 8.0


def test_retrieval_ignores_future_mutation() -> None:
    values = np.arange(20, dtype=float)
    model = fit(values)
    expected = query(model, values, 15)
    values[15:] = np.nan
    assert fit(values).revision == model.revision
    assert query(model, values, 15) == expected


def test_successors_never_overlap_query_or_holdout() -> None:
    values = np.zeros(20)
    model = fit(values)
    for target in (12, 13, 16, 20):
        result = query(model, values, target)
        assert all(
            i < min(model.train_end, target - model.window) for i in result.successor_indices
        )
        assert result.successor_indices == (2, 3)


@pytest.mark.parametrize(
    "series,fold,target",
    [
        ("loto6/n1/raw", "fold-1", 12),
        ("mini/n1/raw", "fold-2", 12),
        ("mini/n1/raw", "fold-1", 11),
    ],
)
def test_retrieval_rejects_wrong_context(series: str, fold: str, target: int) -> None:
    values = np.arange(20)
    with pytest.raises(ValueError):
        fit(values).query(values, series_id=series, fold_id=fold, target_index=target)


def test_retrieval_rejects_revised_train() -> None:
    values = np.arange(20)
    model = fit(values)
    values[0] = 99
    with pytest.raises(ValueError, match="training prefix changed"):
        query(model, values)


def test_retrieval_rejects_short_training_history() -> None:
    with pytest.raises(ValueError, match="insufficient disjoint"):
        FoldWindowRetrieval.fit(
            np.arange(10),
            series_id="mini/n1/raw",
            fold_id="fold-1",
            train_end=10,
            window=5,
            neighbors=1,
        )


def test_retrieval_registry_matches_output() -> None:
    values = np.arange(20)
    model = fit(values)
    registry = FeatureRegistry()
    model.register(registry)
    assert set(registry.names()) == set(query(model, values).features)
    assert registry.get("retrieval_next_mean").version == model.revision
