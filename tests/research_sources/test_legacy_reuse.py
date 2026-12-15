import json
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pytest

from loto.registry.legacy_inventory import inspect_asset
from loto.registry.legacy_reuse import ReuseContext, ReuseEvidence, assess_reuse


def stamp(day: int) -> datetime:
    return datetime(2025, 1, day, tzinfo=UTC)


def context(kind="model") -> ReuseContext:
    return ReuseContext(
        kind,
        "mini",
        "n1",
        "a" * 64,
        "b" * 64,
        "fixture",
        "c" * 40,
        "d" * 64,
        "e" * 64,
        "f" * 64,
        "fold-1",
        1,
        stamp(1),
    )


@pytest.mark.parametrize("kind", ["model", "oof", "hpo"])
def test_match_never_authorizes_execution(tmp_path: Path, kind: str) -> None:
    ctx = context(kind)
    path = tmp_path / "asset.json"
    path.write_text(
        json.dumps(
            {
                "dataset_hash": ctx.dataset_hash,
                "protocol_hash": ctx.protocol_hash,
                "model_revision": ctx.model_revision,
                "seed": ctx.seed,
                "fold_id": ctx.fold_id,
            }
        )
    )
    asset = inspect_asset(tmp_path, path.name)
    evidence = ReuseEvidence(asset.sha256, ctx, "a" * 64, stamp(2), stamp(3))
    decision = assess_reuse(tmp_path, asset, expected=ctx, evidence=evidence, origin=stamp(4))
    assert decision.status == "CANDIDATE_REVALIDATION_REQUIRED"
    assert not decision.execution_allowed


@pytest.mark.parametrize(
    "field,value",
    [
        ("dataset_hash", "0" * 64),
        ("protocol_hash", "0" * 64),
        ("model_revision", "0" * 40),
        ("feature_hash", "0" * 64),
        ("environment_hash", "0" * 64),
        ("parameter_hash", "0" * 64),
        ("seed", 2),
        ("fold_id", "other"),
        ("series_id", "n2"),
        ("game", "loto6"),
    ],
)
def test_context_mismatch(tmp_path: Path, field: str, value: object) -> None:
    path = tmp_path / "model.bin"
    path.write_bytes(b"opaque fixture")
    asset = inspect_asset(tmp_path, path.name)
    ctx = context()
    decision = assess_reuse(
        tmp_path,
        asset,
        expected=ctx,
        evidence=ReuseEvidence(asset.sha256, replace(ctx, **{field: value})),
        origin=stamp(4),
    )
    assert decision.status == "BLOCKED"
    assert f"CONTEXT_MISMATCH:{field}" in decision.reasons
    assert not decision.execution_allowed


def test_changed_asset_blocked(tmp_path: Path) -> None:
    path = tmp_path / "model.bin"
    path.write_bytes(b"before")
    asset = inspect_asset(tmp_path, path.name)
    path.write_bytes(b"after")
    ctx = context()
    result = assess_reuse(
        tmp_path, asset, expected=ctx, evidence=ReuseEvidence(asset.sha256, ctx), origin=stamp(4)
    )
    assert "ASSET_MISMATCH" in result.reasons


def test_oof_missing_provenance_and_late_seal(tmp_path: Path) -> None:
    path = tmp_path / "oof.json"
    path.write_text("{}")
    asset = inspect_asset(tmp_path, path.name)
    ctx = context("oof")
    result = assess_reuse(
        tmp_path,
        asset,
        expected=ctx,
        evidence=ReuseEvidence(asset.sha256, ctx, "a" * 64, stamp(3), stamp(3)),
        origin=stamp(4),
    )
    assert result.status == "BLOCKED"
    assert "INCOMPLETE_PROVENANCE" in result.reasons
    assert "PREDICTION_CHRONOLOGY_INVALID" in result.reasons


def test_future_training_blocked(tmp_path: Path) -> None:
    path = tmp_path / "model.bin"
    path.write_bytes(b"fixture")
    asset = inspect_asset(tmp_path, path.name)
    ctx = replace(context(), train_end=stamp(5))
    result = assess_reuse(
        tmp_path, asset, expected=ctx, evidence=ReuseEvidence(asset.sha256, ctx), origin=stamp(4)
    )
    assert "TRAIN_AFTER_ORIGIN" in result.reasons
