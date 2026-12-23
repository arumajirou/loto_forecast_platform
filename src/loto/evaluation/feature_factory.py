"""Deterministic, leakage-safe candidate feature factory for the unified campaign.

Every feature for a target draw ``t`` is computed from ``history``, which the caller must
already have sliced to rows strictly before ``t`` (``matrix[:idx]``). This module never
receives the target row or any future row, so leakage is structurally impossible rather than
merely tested for: there is no argument through which a future value could reach a feature.

The feature set and its parameters are frozen into :data:`FEATURE_DEFINITIONS`, whose
combined SHA-256 (:func:`feature_manifest_sha256`) is folded into the evaluation protocol's
feature-manifest identity so any change to a feature name, version, parameter, or
availability rule changes ``protocol_hash``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np

from loto.evaluation.protocol_v2 import canonical_sha256
from loto.game.geometry import GameGeometry

FEATURE_FACTORY_VERSION = "1.2.0"

FEATURE_GROUP_IDS: tuple[str, ...] = (
    "G1_frequency",
    "G2_gap",
    "G3_distance_within_tau",
    "G4_transition",
    "G5_cross_position",
)

FREQ_WINDOWS: tuple[int, ...] = (3, 5, 10, 20, 50, 100, 250)
EWMA_DECAYS: tuple[float, ...] = (0.9, 0.95, 0.99)
DISTANCE_LAGS: tuple[int, ...] = (1, 2, 3)
MIN_DISTANCE_WINDOWS: tuple[int, ...] = (5, 10, 20)
WITHIN1_WINDOWS: tuple[int, ...] = (5, 10, 20)
TRANSITION_SMOOTHING_ALPHA = 1.0
AVAILABILITY_RULE = "rows_strictly_before_target"


def _decay_key(decay: float) -> str:
    return f"{int(round(decay * 1000)):03d}"


def compute_slot_features(
    history: np.ndarray,
    slot: int,
    candidate: int,
    geometry: GameGeometry,
) -> dict[str, float]:
    """Deterministic features for one (slot, candidate) pair.

    ``history`` is the full position matrix already sliced to rows strictly before the
    target draw (shape ``(n, positions)``); ``slot`` and ``candidate`` select the position
    and value being scored.
    """
    slot_history = history[:, slot]
    n = len(slot_history)
    max_distance = float(geometry.value_max - geometry.value_min)
    features: dict[str, float] = {}

    for window in FREQ_WINDOWS:
        recent = slot_history[max(0, n - window) :]
        features[f"freq_w{window}"] = float(np.mean(recent == candidate)) if len(recent) else 0.0
    features["freq_all"] = float(np.mean(slot_history == candidate)) if n else 0.0

    if n:
        ages = np.arange(n - 1, -1, -1, dtype=float)
        matched = (slot_history == candidate).astype(float)
        for decay in EWMA_DECAYS:
            weights = decay**ages
            weight_sum = float(np.sum(weights))
            value = float(np.sum(weights * matched) / weight_sum) if weight_sum > 0 else 0.0
            features[f"ewma_freq_d{_decay_key(decay)}"] = value
    else:
        for decay in EWMA_DECAYS:
            features[f"ewma_freq_d{_decay_key(decay)}"] = 0.0

    matches = np.flatnonzero(slot_history == candidate)
    gap_draws = float(n - int(matches[-1])) if len(matches) else float(n + 1)
    features["gap_draws"] = gap_draws
    features["normalized_gap"] = gap_draws / n if n else 0.0
    if len(matches) >= 2:
        mean_gap = float(np.mean(np.diff(matches)))
    elif len(matches) == 1:
        mean_gap = float(n)
    else:
        mean_gap = float(n) if n else 1.0
    features["gap_vs_mean_gap"] = gap_draws / mean_gap if mean_gap > 0 else 0.0
    features["recurrence_hazard"] = 1.0 / mean_gap if mean_gap > 0 else 0.0

    for lag in DISTANCE_LAGS:
        if n >= lag:
            features[f"distance_last{lag}"] = float(abs(int(slot_history[-lag]) - candidate))
        else:
            features[f"distance_last{lag}"] = max_distance

    for window in MIN_DISTANCE_WINDOWS:
        recent = slot_history[max(0, n - window) :]
        if len(recent):
            features[f"min_distance_last{window}"] = float(np.min(np.abs(recent - candidate)))
        else:
            features[f"min_distance_last{window}"] = max_distance

    for window in WITHIN1_WINDOWS:
        recent = slot_history[max(0, n - window) :]
        if len(recent):
            count = float(np.sum(np.abs(recent - candidate) <= 1))
            features[f"within1_count_w{window}"] = count
            features[f"within1_rate_w{window}"] = count / len(recent)
        else:
            features[f"within1_count_w{window}"] = 0.0
            features[f"within1_rate_w{window}"] = 0.0

    universe_size = geometry.universe_size
    if n >= 1:
        current_last = int(slot_history[-1])
        prev_values = slot_history[:-1]
        next_values = slot_history[1:]
        from_current_last = prev_values == current_last
        denom_1 = int(np.sum(from_current_last))
        numer_1 = int(np.sum(from_current_last & (next_values == candidate)))
    else:
        denom_1 = 0
        numer_1 = 0
    features["transition_prob_1step"] = float(numer_1 / denom_1) if denom_1 else 0.0
    features["transition_prob_smoothed"] = float(
        (numer_1 + TRANSITION_SMOOTHING_ALPHA)
        / (denom_1 + TRANSITION_SMOOTHING_ALPHA * universe_size)
    )

    if n >= 2:
        context_first = int(slot_history[-2])
        context_second = int(slot_history[-1])
        prev_first = slot_history[:-2]
        prev_second = slot_history[1:-1]
        next2_values = slot_history[2:]
        from_current_context = (prev_first == context_first) & (prev_second == context_second)
        denom_2 = int(np.sum(from_current_context))
        numer_2 = int(np.sum(from_current_context & (next2_values == candidate)))
    else:
        denom_2 = 0
        numer_2 = 0
    features["transition_prob_2step"] = float(numer_2 / denom_2) if denom_2 else 0.0

    positions = history.shape[1]
    if n >= 1 and positions > 1:
        prev_row = history[-1]
        other_values = np.asarray([prev_row[s] for s in range(positions) if s != slot], dtype=float)
        features["prev_draw_other_position_match_rate"] = float(np.mean(other_values == candidate))
        features["prev_draw_other_position_min_distance"] = float(
            np.min(np.abs(other_values - candidate))
        )
    else:
        features["prev_draw_other_position_match_rate"] = 0.0
        features["prev_draw_other_position_min_distance"] = max_distance

    return features


@dataclass(frozen=True, slots=True)
class FeatureDefinition:
    """Frozen identity of a single feature: name, version, parameters, availability."""

    name: str
    group: str
    version: str
    parameters: dict[str, Any] = field(default_factory=dict)
    availability_rule: str = AVAILABILITY_RULE

    def canonical_payload(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "group": self.group,
            "version": self.version,
            "parameters": self.parameters,
            "availability_rule": self.availability_rule,
        }

    @property
    def sha256(self) -> str:
        return canonical_sha256(self.canonical_payload())


def _build_feature_definitions() -> tuple[FeatureDefinition, ...]:
    definitions: list[FeatureDefinition] = []

    def add(
        name: str,
        group: str,
        parameters: dict[str, Any] | None = None,
    ) -> None:
        if group not in FEATURE_GROUP_IDS:
            raise ValueError(f"unknown frozen feature group: {group}")
        definitions.append(
            FeatureDefinition(
                name=name,
                group=group,
                version=FEATURE_FACTORY_VERSION,
                parameters={} if parameters is None else parameters,
            )
        )

    for window in FREQ_WINDOWS:
        add(f"freq_w{window}", "G1_frequency", {"window": window})
    add("freq_all", "G1_frequency")
    for decay in EWMA_DECAYS:
        add(f"ewma_freq_d{_decay_key(decay)}", "G1_frequency", {"decay": decay})
    for name in ("gap_draws", "normalized_gap", "gap_vs_mean_gap", "recurrence_hazard"):
        add(name, "G2_gap")
    for lag in DISTANCE_LAGS:
        add(f"distance_last{lag}", "G3_distance_within_tau", {"lag": lag})
    for window in MIN_DISTANCE_WINDOWS:
        add(f"min_distance_last{window}", "G3_distance_within_tau", {"window": window})
    for window in WITHIN1_WINDOWS:
        add(
            f"within1_count_w{window}",
            "G3_distance_within_tau",
            {"window": window, "tau": 1},
        )
        add(
            f"within1_rate_w{window}",
            "G3_distance_within_tau",
            {"window": window, "tau": 1},
        )
    add("transition_prob_1step", "G4_transition")
    add("transition_prob_2step", "G4_transition")
    add(
        "transition_prob_smoothed",
        "G4_transition",
        {"smoothing_alpha": TRANSITION_SMOOTHING_ALPHA},
    )
    for name in (
        "prev_draw_other_position_match_rate",
        "prev_draw_other_position_min_distance",
    ):
        add(name, "G5_cross_position")
    return tuple(definitions)


FEATURE_DEFINITIONS: tuple[FeatureDefinition, ...] = _build_feature_definitions()

# These are model inputs, but not historical engineered Accuracy-v2 features.  They are
# nevertheless identified so a feature artifact describes the full effective candidate-model
# input matrix and has no silent orphan columns.
STRUCTURAL_MODEL_INPUTS: tuple[dict[str, str], ...] = (
    {"name": "slot_index", "role": "structural_context"},
    {"name": "slot_scaled", "role": "structural_context"},
    {"name": "candidate_scaled", "role": "structural_context"},
)

NON_FEATURE_COLUMNS: tuple[str, ...] = (
    "draw_no",
    "candidate_number",
    "selected",
)


def feature_names() -> tuple[str, ...]:
    return tuple(definition.name for definition in FEATURE_DEFINITIONS)


def feature_identities_payload() -> dict[str, Any]:
    """Frozen feature-group and effective-input identity for Accuracy-v2."""

    groups = {
        group: [definition.name for definition in FEATURE_DEFINITIONS if definition.group == group]
        for group in FEATURE_GROUP_IDS
    }
    names = [definition.name for definition in FEATURE_DEFINITIONS]
    if len(names) != len(set(names)) or set(names) != set().union(*map(set, groups.values())):
        raise AssertionError("frozen feature identities must be unique and grouped exactly once")
    return {
        "schema_version": "accuracy-v2-feature-identities-v1",
        "factory_version": FEATURE_FACTORY_VERSION,
        "availability_rule": AVAILABILITY_RULE,
        "feature_groups": groups,
        "features": [definition.canonical_payload() for definition in FEATURE_DEFINITIONS],
        "structural_model_inputs": list(STRUCTURAL_MODEL_INPUTS),
        "non_feature_columns": list(NON_FEATURE_COLUMNS),
        "selection_policy": {
            "outer_oof_feature_selection": "FORBIDDEN",
            "subset_selection": "INNER_TRAIN_OOF_ONLY_IF_IMPLEMENTED",
            "current_feature_set": "FROZEN_ALL_GROUPS",
        },
    }


def feature_manifest_payload() -> dict[str, Any]:
    return {
        "factory_version": FEATURE_FACTORY_VERSION,
        "feature_identities": feature_identities_payload(),
    }


def feature_manifest_sha256() -> str:
    return canonical_sha256(feature_manifest_payload())
