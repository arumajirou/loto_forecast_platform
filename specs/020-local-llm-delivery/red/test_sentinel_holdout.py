"""T-5092 (issue 489): sentinel controls score held-out rows only."""

from __future__ import annotations

import numpy as np
import pytest

from loto.evaluation.sentinel import permutation_sentinel, time_shift_sentinel


def _mae(y_true: np.ndarray, y_pred: np.ndarray) -> float:
    return float(np.abs(np.asarray(y_true) - np.asarray(y_pred)).mean())


def _one_nn(x_train: np.ndarray, y_train: np.ndarray, x_test: np.ndarray) -> np.ndarray:
    dist = np.linalg.norm(x_test[:, None, :] - x_train[None, :, :], axis=2)
    return y_train[np.argmin(dist, axis=1)]


def _copy_x_test(x_train: np.ndarray, y_train: np.ndarray, x_test: np.ndarray) -> np.ndarray:
    del x_train, y_train
    return np.asarray(x_test)


def _identity_features(labels: np.ndarray) -> np.ndarray:
    return np.asarray(labels, dtype=float)


def test_one_nn_on_random_data_does_not_trip_either_control() -> None:
    rng = np.random.default_rng(0)
    n, k = 60, 7
    x = rng.random((n, 3))
    y = rng.integers(1, 38, size=(n, k)).astype(float)
    split = (36, 6, 17)
    # E|U-V| for independent uniform {1..37} is (37**2 - 1) / (3 * 37) ~ 12.32.
    chance_mae = (37**2 - 1) / (3 * 37)
    perm = permutation_sentinel(
        _one_nn,
        x,
        y,
        _mae,
        baseline=chance_mae,
        higher_is_better=False,
        tolerance=4.0,
        n_repeats=3,
        split=split,
    )
    shift = time_shift_sentinel(
        _one_nn,
        x,
        y,
        _mae,
        baseline=chance_mae,
        higher_is_better=False,
        tolerance=4.0,
        split=split,
    )
    assert not perm.tripped
    assert not shift.tripped


def test_permutation_trips_when_features_are_built_from_labels() -> None:
    rng = np.random.default_rng(1)
    n, k = 40, 7
    y = rng.integers(1, 38, size=(n, k)).astype(float)
    v = permutation_sentinel(
        _copy_x_test,
        _identity_features,
        y,
        _mae,
        baseline=10.0,
        higher_is_better=False,
        tolerance=1.0,
        n_repeats=3,
        split=(24, 4, 12),
    )
    assert v.tripped
    assert v.control == "permutation"
    assert v.observed == pytest.approx(0.0)


def test_time_shift_trips_when_features_look_one_row_ahead() -> None:
    rng = np.random.default_rng(2)
    n, k = 40, 7
    y = rng.integers(1, 38, size=(n, k)).astype(float)
    features = np.roll(y, -1, axis=0)  # features[i] = labels[i + 1]
    v = time_shift_sentinel(
        _copy_x_test,
        features,
        y,
        _mae,
        baseline=10.0,
        higher_is_better=False,
        tolerance=1.0,
        split=(24, 4, 11),
    )
    assert v.tripped
    assert v.control == "time_shift"
    assert v.observed == pytest.approx(0.0)


def test_permutation_keeps_train_and_test_segments_and_excludes_gap() -> None:
    n, train, gap, test = 12, 6, 2, 4
    y = np.arange(n, dtype=float).reshape(-1, 1)
    x = np.arange(n, dtype=float).reshape(-1, 1)
    rec_y_train: list[np.ndarray] = []
    rec_y_true: list[np.ndarray] = []

    def fit(x_tr: np.ndarray, y_tr: np.ndarray, x_te: np.ndarray) -> np.ndarray:
        rec_y_train.append(np.asarray(y_tr).ravel().copy())
        return np.asarray(x_te)

    def score(y_true: np.ndarray, y_pred: np.ndarray) -> float:
        rec_y_true.append(np.asarray(y_true).ravel().copy())
        return 0.0

    permutation_sentinel(
        fit,
        x,
        y,
        score,
        baseline=0.0,
        higher_is_better=False,
        tolerance=0.0,
        n_repeats=1,
        split=(train, gap, test),
    )
    assert len(rec_y_train) == 1
    assert sorted(rec_y_train[0].tolist()) == [float(i) for i in range(train)]
    assert sorted(rec_y_true[0].tolist()) == [float(i) for i in range(train + gap, n)]
    gap_rows = {float(i) for i in range(train, train + gap)}
    assert not (gap_rows & set(rec_y_train[0].tolist()))
    assert not (gap_rows & set(rec_y_true[0].tolist()))


def test_split_rejects_invalid_sizes() -> None:
    x = np.zeros((8, 1))
    y = np.zeros((8, 1))
    with pytest.raises(ValueError, match="split"):
        permutation_sentinel(_copy_x_test, x, y, _mae, baseline=0.0, split=(0, 1, 2))
    with pytest.raises(ValueError, match="split"):
        permutation_sentinel(_copy_x_test, x, y, _mae, baseline=0.0, split=(2, 1, 0))
    with pytest.raises(ValueError, match="split"):
        permutation_sentinel(_copy_x_test, x, y, _mae, baseline=0.0, split=(2, -1, 2))
    with pytest.raises(ValueError, match="split"):
        permutation_sentinel(_copy_x_test, x, y, _mae, baseline=0.0, split=(5, 2, 3))
