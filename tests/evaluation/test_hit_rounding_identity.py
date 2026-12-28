"""T-5004 (issue 480): protocol identity carries hit_rounding and refuses mixing."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from loto.evaluation.protocol_v2 import (
    BaselineManifest,
    EvaluationProtocolV2,
    GameGeometryIdentity,
    IdentityRef,
    MetricManifest,
    ResourceBudget,
    assert_protocols_comparable,
    read_protocol_artifact,
)

SHA = "a" * 64
GIT_SHA = "b" * 40


def _protocol(**updates: object) -> EvaluationProtocolV2:
    payload: dict[str, object] = {
        "game_geometry": GameGeometryIdentity(
            game="loto7",
            family="select",
            positions=7,
            universe_size=37,
            value_min=1,
            value_max=37,
            ascending=True,
        ),
        "data_snapshot": IdentityRef(identity="raw-001", sha256=SHA),
        "split_manifest": IdentityRef(identity="split-001", sha256=SHA),
        "feature_manifest": IdentityRef(identity="feature-001", sha256=SHA),
        "metric_manifest": MetricManifest(),
        "baseline_manifest": BaselineManifest(),
        "alpha": 0.05,
        "multiplicity_correction": "romano_wolf",
        "bootstrap_method": "paired_draw",
        "bootstrap_repetitions": 1000,
        "conformal_method": "split_conformal",
        "conformal_alpha": 0.1,
        "sentinel_inventory": ("permutation", "time_shift"),
        "sentinel_repetitions": 10,
        "post_processing_identity": IdentityRef(identity="round_clip", sha256=SHA),
        "reconciliation_identity": IdentityRef(identity="strict_ascending", sha256=SHA),
        "seed_inventory": (1, 42, 2026),
        "search_space_identity": IdentityRef(identity="search-v1", sha256=SHA),
        "resource_budget": ResourceBudget(
            cpu_count=8,
            gpu_count=1,
            gpu_memory_bytes=16_000_000_000,
            wall_time_seconds=3600,
            max_trials=20,
            parallel_trials=4,
        ),
        "package_versions": {"numpy": "2.0.0", "pydantic": "2.10.0"},
        "code_hash": SHA,
        "git_commit": GIT_SHA,
    }
    payload.update(updates)
    return EvaluationProtocolV2.model_validate(payload)


def test_new_protocol_defaults_to_half_up_v1() -> None:
    assert _protocol().hit_rounding == "half_up_v1"


def test_raw_v0_is_accepted_and_unknown_values_are_rejected() -> None:
    assert _protocol(hit_rounding="raw_v0").hit_rounding == "raw_v0"
    with pytest.raises(ValidationError):
        _protocol(hit_rounding="half_even_v1")


def test_hit_rounding_change_changes_protocol_hash() -> None:
    left = _protocol()
    right = left.model_copy(update={"hit_rounding": "raw_v0"})
    assert left.protocol_hash != right.protocol_hash


def test_stored_record_without_field_reads_as_raw_v0(tmp_path: Path) -> None:
    payload = _protocol().model_dump(mode="python")
    payload.pop("hit_rounding", None)
    path = tmp_path / "legacy-v2.json"
    original = json.dumps(payload).encode("utf-8")
    path.write_bytes(original)
    loaded = read_protocol_artifact(path)
    assert isinstance(loaded, EvaluationProtocolV2)
    assert loaded.hit_rounding == "raw_v0"
    assert path.read_bytes() == original


def test_comparability_refuses_different_rounding_and_accepts_equal() -> None:
    left = _protocol()
    right = left.model_copy(update={"hit_rounding": "raw_v0"})
    with pytest.raises(ValueError, match="hit_rounding"):
        assert_protocols_comparable(left, right)
    assert_protocols_comparable(_protocol(), _protocol())
