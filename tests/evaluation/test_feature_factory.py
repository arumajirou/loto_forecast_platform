from __future__ import annotations

import numpy as np
import pytest

from loto.evaluation.feature_factory import (
    FEATURE_DEFINITIONS,
    compute_slot_features,
    feature_manifest_sha256,
    feature_names,
)
from loto.evaluation.unified_campaign import _slot_candidate_rows
from loto.game.geometry import geometry_for


def _digit_history(rng: np.random.Generator, rows: int, positions: int) -> np.ndarray:
    return rng.integers(0, 10, size=(rows, positions))


def test_leakage_sentinel_target_row_mutation_does_not_change_features() -> None:
    """Mutating the target row's own value must not change its computed features."""
    geometry = geometry_for("numbers4")
    rng = np.random.default_rng(11)
    full = _digit_history(rng, rows=40, positions=geometry.positions)
    idx = 25
    past = full[:idx].copy()

    baseline = compute_slot_features(past, slot=2, candidate=6, geometry=geometry)

    mutated_full = full.copy()
    mutated_full[idx] = (mutated_full[idx] + 1) % 10
    mutated_past = mutated_full[:idx]
    np.testing.assert_array_equal(past, mutated_past)
    mutated = compute_slot_features(mutated_past, slot=2, candidate=6, geometry=geometry)

    assert baseline == mutated


def test_leakage_sentinel_future_row_mutation_does_not_change_features() -> None:
    """Mutating any row at or after the target index must not change target features."""
    geometry = geometry_for("numbers4")
    rng = np.random.default_rng(13)
    full = _digit_history(rng, rows=40, positions=geometry.positions)
    idx = 20
    past = full[:idx]

    baseline = compute_slot_features(past, slot=1, candidate=3, geometry=geometry)

    mutated_full = full.copy()
    mutated_full[idx:] = (mutated_full[idx:] + 7) % 10
    mutated_past = mutated_full[:idx]

    mutated = compute_slot_features(mutated_past, slot=1, candidate=3, geometry=geometry)

    assert baseline == mutated


def test_leakage_sentinel_via_slot_candidate_rows_train_matrix() -> None:
    """The train-mode candidate matrix for row t must be unaffected by mutating row t or later."""
    import pandas as pd

    geometry = geometry_for("numbers3")
    rng = np.random.default_rng(5)
    rows = 24
    matrix = _digit_history(rng, rows=rows, positions=geometry.positions)
    columns = geometry.column_names()
    frame = pd.DataFrame(matrix, columns=columns)
    frame.insert(0, "draw_no", np.arange(1, rows + 1))

    target_idx = 10
    features_before = _slot_candidate_rows(
        frame, geometry, target_mode="within_tau", tau=1, query_only=False
    )
    row_before = features_before[features_before["draw_no"] == target_idx + 1].reset_index(
        drop=True
    )

    mutated_matrix = matrix.copy()
    mutated_matrix[target_idx:] = (mutated_matrix[target_idx:] + 4) % 10
    mutated_frame = pd.DataFrame(mutated_matrix, columns=columns)
    mutated_frame.insert(0, "draw_no", np.arange(1, rows + 1))

    features_after = _slot_candidate_rows(
        mutated_frame, geometry, target_mode="within_tau", tau=1, query_only=False
    )
    row_after = features_after[features_after["draw_no"] == target_idx + 1].reset_index(drop=True)

    feature_columns = [col for col in row_before.columns if col not in {"selected"}]
    pd = __import__("pandas")
    pd.testing.assert_frame_equal(row_before[feature_columns], row_after[feature_columns])


@pytest.mark.parametrize(
    ("actual", "positive_candidates"),
    [
        (0, {0, 1}),
        (5, {4, 5, 6}),
        (9, {8, 9}),
    ],
)
def test_within_tau_boundary_selected_labels(actual: int, positive_candidates: set[int]) -> None:
    import pandas as pd

    geometry = geometry_for("numbers3")
    rows = 5
    matrix = np.zeros((rows, geometry.positions), dtype=int)
    matrix[-1, 0] = actual
    columns = geometry.column_names()
    frame = pd.DataFrame(matrix, columns=columns)
    frame.insert(0, "draw_no", np.arange(1, rows + 1))

    features = _slot_candidate_rows(
        frame, geometry, target_mode="within_tau", tau=1, query_only=False
    )
    target_row = features[(features["draw_no"] == rows) & (features["slot_index"] == 1)]
    for _, entry in target_row.iterrows():
        candidate = int(entry["candidate_number"])
        expected = 1 if candidate in positive_candidates else 0
        assert int(entry["selected"]) == expected, candidate


def test_exact_match_target_formula_is_unchanged() -> None:
    import pandas as pd

    geometry = geometry_for("numbers3")
    rows = 5
    matrix = np.zeros((rows, geometry.positions), dtype=int)
    matrix[-1, 0] = 5
    columns = geometry.column_names()
    frame = pd.DataFrame(matrix, columns=columns)
    frame.insert(0, "draw_no", np.arange(1, rows + 1))

    features = _slot_candidate_rows(
        frame, geometry, target_mode="exact_match", tau=1, query_only=False
    )
    target_row = features[(features["draw_no"] == rows) & (features["slot_index"] == 1)]
    for _, entry in target_row.iterrows():
        candidate = int(entry["candidate_number"])
        expected = 1 if candidate == 5 else 0
        assert int(entry["selected"]) == expected, candidate


def test_feature_manifest_sha256_is_deterministic() -> None:
    assert feature_manifest_sha256() == feature_manifest_sha256()
    assert len(feature_manifest_sha256()) == 64
    assert len(feature_names()) == len(FEATURE_DEFINITIONS)
    assert len(set(feature_names())) == len(feature_names())


def test_compute_slot_features_empty_history_is_finite_and_deterministic() -> None:
    geometry = geometry_for("numbers4")
    empty = np.zeros((0, geometry.positions), dtype=int)
    features = compute_slot_features(empty, slot=0, candidate=3, geometry=geometry)
    assert set(features) == set(feature_names())
    assert all(np.isfinite(value) for value in features.values())


def test_transition_prob_1step_and_2step_condition_on_current_state() -> None:
    """transition_prob_{1,2}step must condition on the actually observed last (two) values,
    not on the candidate itself (self-transition), so the feature answers "what tends to
    follow the current state" rather than "how often does the candidate repeat itself".
    """
    geometry = geometry_for("numbers3")
    # slot values: 3, 7, 3, 2, 3, 7, 3 (current_last=3, context=(7, 3))
    slot_values = np.array([3, 7, 3, 2, 3, 7, 3])
    history = np.zeros((len(slot_values), geometry.positions), dtype=int)
    history[:, 0] = slot_values

    features_7 = compute_slot_features(history, slot=0, candidate=7, geometry=geometry)
    features_2 = compute_slot_features(history, slot=0, candidate=2, geometry=geometry)
    features_3 = compute_slot_features(history, slot=0, candidate=3, geometry=geometry)

    # 1-step: previous==current_last(3) occurs at indexes 0, 2, 4 (3 times); the values that
    # followed those occurrences are 7, 2, 7 respectively, so P(next=7|prev=3)=2/3,
    # P(next=2|prev=3)=1/3, P(next=3|prev=3)=0 (self-transition never observed here).
    assert features_7["transition_prob_1step"] == pytest.approx(2 / 3)
    assert features_2["transition_prob_1step"] == pytest.approx(1 / 3)
    assert features_3["transition_prob_1step"] == pytest.approx(0.0)
    assert features_7["transition_prob_smoothed"] == pytest.approx(
        (2 + 1.0) / (3 + 1.0 * geometry.universe_size)
    )

    # 2-step: previous_two==(7, 3) occurs once (indexes 1, 2), followed by 2 at index 3.
    assert features_2["transition_prob_2step"] == pytest.approx(1.0)
    assert features_7["transition_prob_2step"] == pytest.approx(0.0)
    assert features_3["transition_prob_2step"] == pytest.approx(0.0)


def test_transition_prob_fallback_when_history_insufficient() -> None:
    geometry = geometry_for("numbers3")
    single = np.zeros((1, geometry.positions), dtype=int)
    features_single = compute_slot_features(single, slot=0, candidate=5, geometry=geometry)
    assert features_single["transition_prob_1step"] == 0.0
    assert features_single["transition_prob_2step"] == 0.0

    two = np.zeros((2, geometry.positions), dtype=int)
    features_two = compute_slot_features(two, slot=0, candidate=5, geometry=geometry)
    assert features_two["transition_prob_2step"] == 0.0
