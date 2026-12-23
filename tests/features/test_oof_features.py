from __future__ import annotations

from dataclasses import replace

import pandas as pd
import pytest

from loto.features.oof_features import ActualRecord, OOFeatureRegistry, OOFRecord, residual_feature


def stamp(day: int) -> pd.Timestamp:
    return pd.Timestamp(f"2025-01-{day:02d}T00:00:00Z")


def record() -> OOFRecord:
    return OOFRecord(
        ("mini", "n1", "raw"),
        "fixture",
        "a" * 40,
        "fold-1",
        1,
        "b" * 64,
        stamp(1),
        stamp(2),
        stamp(4),
        stamp(3),
        5.0,
    )


def test_latest_sealed_prediction() -> None:
    row = record()
    registry = OOFeatureRegistry()
    registry.register(row, expected_digest=row.digest)
    assert (
        registry.latest(
            series_id=row.series_id,
            model_id=row.model_id,
            model_revision=row.model_revision,
            protocol_hash=row.protocol_hash,
            seed=row.seed,
            origin=stamp(5),
        )
        == row
    )


@pytest.mark.parametrize(
    "field,value",
    [
        ("train_end", stamp(4)),
        ("available_at", stamp(4)),
        ("origin", stamp(5)),
        ("prediction", float("nan")),
        ("model_revision", "main"),
    ],
)
def test_invalid_oof_record(field: str, value: object) -> None:
    with pytest.raises(ValueError):
        replace(record(), **{field: value})


def test_seal_and_duplicate_rejected() -> None:
    row = record()
    registry = OOFeatureRegistry()
    with pytest.raises(ValueError, match="seal"):
        registry.register(replace(row, prediction=9.0), expected_digest=row.digest)
    registry.register(row, expected_digest=row.digest)
    with pytest.raises(ValueError, match="duplicate"):
        registry.register(row, expected_digest=row.digest)


@pytest.mark.parametrize("case", ["future", "series", "revision", "seed", "protocol"])
def test_registry_isolation(case: str) -> None:
    row = record()
    registry = OOFeatureRegistry()
    registry.register(row, expected_digest=row.digest)
    with pytest.raises(ValueError, match="no eligible"):
        registry.latest(
            series_id=("loto6", "n1", "raw") if case == "series" else row.series_id,
            model_id=row.model_id,
            model_revision="c" * 40 if case == "revision" else row.model_revision,
            protocol_hash="d" * 64 if case == "protocol" else row.protocol_hash,
            seed=2 if case == "seed" else row.seed,
            origin=stamp(4) if case == "future" else stamp(5),
        )


def test_residual_only_after_actual_publication() -> None:
    row = record()
    actual = ActualRecord(row.series_id, row.target, stamp(6), 8.0)
    with pytest.raises(ValueError, match="not available"):
        residual_feature(row, actual, origin=stamp(5), expected_digest=row.digest)
    assert residual_feature(row, actual, origin=stamp(6), expected_digest=row.digest) == 3.0


def test_residual_rejects_cross_series_actual() -> None:
    row = record()
    actual = ActualRecord(("mini", "n2", "raw"), row.target, stamp(5), 8.0)
    with pytest.raises(ValueError, match="identity mismatch"):
        residual_feature(row, actual, origin=stamp(6), expected_digest=row.digest)
