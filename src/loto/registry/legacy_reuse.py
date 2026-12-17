"""Fail-closed compatibility screening; never certifies or loads legacy models."""

from __future__ import annotations

import re
from dataclasses import dataclass, fields
from datetime import datetime
from pathlib import Path
from typing import Literal

from loto.game.geometry import known_games
from loto.registry.legacy_inventory import LegacyAsset, inspect_asset

AssetKind = Literal["model", "oof", "hpo"]


@dataclass(frozen=True)
class ReuseContext:
    kind: AssetKind
    game: str
    series_id: str
    dataset_hash: str
    protocol_hash: str
    model_id: str
    model_revision: str
    feature_hash: str
    environment_hash: str
    parameter_hash: str
    fold_id: str
    seed: int
    train_end: datetime

    def __post_init__(self) -> None:
        if self.kind not in {"model", "oof", "hpo"} or self.game not in known_games():
            raise ValueError("unknown asset kind or game")
        for name in ("series_id", "model_id", "fold_id"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError("missing context identity")
        for name in (
            "dataset_hash",
            "protocol_hash",
            "feature_hash",
            "environment_hash",
            "parameter_hash",
            "model_revision",
        ):
            pattern = r"[0-9a-f]{40}|[0-9a-f]{64}" if name == "model_revision" else r"[0-9a-f]{64}"
            value = getattr(self, name)
            if not isinstance(value, str) or re.fullmatch(pattern, value) is None:
                raise ValueError("invalid context digest")
        if type(self.seed) is not int:
            raise ValueError("invalid seed")
        _aware(self.train_end)


def _aware(value: datetime) -> None:
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValueError("timezone-aware timestamp required")


@dataclass(frozen=True)
class ReuseEvidence:
    asset_sha256: str
    context: ReuseContext
    prediction_seal: str | None = None
    prediction_sealed_at: datetime | None = None
    target_time: datetime | None = None


@dataclass(frozen=True)
class ReuseDecision:
    status: Literal["BLOCKED", "CANDIDATE_REVALIDATION_REQUIRED"]
    reasons: tuple[str, ...]
    execution_allowed: bool = False


def assess_reuse(
    root: Path,
    asset: LegacyAsset,
    *,
    expected: ReuseContext,
    evidence: ReuseEvidence,
    origin: datetime,
    parse_limit: int = 8 * 1024 * 1024,
) -> ReuseDecision:
    """Check caller-supplied context against independently supplied expectations.

    Evidence is a declaration, not a trusted attestation. A match never
    authorizes deserialization, inference, HPO transfer or formal ranking.
    """
    _aware(origin)
    reasons: list[str] = []
    current = inspect_asset(root, asset.relative_path, parse_limit=parse_limit)
    if current != asset or current.sha256 != evidence.asset_sha256:
        reasons.append("ASSET_MISMATCH")
    for field in fields(ReuseContext):
        if getattr(expected, field.name) != getattr(evidence.context, field.name):
            reasons.append(f"CONTEXT_MISMATCH:{field.name}")
    if expected.train_end > origin or evidence.context.train_end > origin:
        reasons.append("TRAIN_AFTER_ORIGIN")
    if expected.kind in {"oof", "hpo"}:
        if current.format_status != "PARSED":
            reasons.append("ASSET_NOT_PARSED")
        if current.missing_provenance or current.invalid_provenance:
            reasons.append("INCOMPLETE_PROVENANCE")
    if expected.kind == "oof":
        seal = evidence.prediction_seal
        sealed_at = evidence.prediction_sealed_at
        target = evidence.target_time
        if not isinstance(seal, str) or not re.fullmatch(r"[0-9a-f]{64}", seal):
            reasons.append("PREDICTION_SEAL_MISSING")
        if sealed_at is None or target is None:
            reasons.append("PREDICTION_TIMES_MISSING")
        else:
            _aware(sealed_at)
            _aware(target)
            if not evidence.context.train_end <= sealed_at < target < origin:
                reasons.append("PREDICTION_CHRONOLOGY_INVALID")
    if reasons:
        return ReuseDecision("BLOCKED", tuple(reasons))
    return ReuseDecision("CANDIDATE_REVALIDATION_REQUIRED", ("INDEPENDENT_REVALIDATION_REQUIRED",))
