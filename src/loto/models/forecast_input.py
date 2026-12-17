from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from loto.features.hash import frame_hash, protocol_hash, stable_hash
from loto.features.registry import FeatureRegistry
from loto.features.spec import Availability


@dataclass(frozen=True)
class ForecastInput:
    history: pd.DataFrame
    historical_exogenous: pd.DataFrame | None
    future_exogenous: pd.DataFrame | None
    static_exogenous: pd.DataFrame | None
    feature_columns: tuple[str, ...]
    target_columns: tuple[str, ...]
    cutoff_draw: int | None
    cutoff_time: pd.Timestamp | None
    feature_set_hash: str
    source_data_hash: str
    exogenous_hash: str = ""
    strict: bool = False

    @classmethod
    def build(
        cls,
        *,
        history: pd.DataFrame,
        registry: FeatureRegistry,
        target_columns: tuple[str, ...],
        historical_exogenous: pd.DataFrame | None = None,
        future_exogenous: pd.DataFrame | None = None,
        static_exogenous: pd.DataFrame | None = None,
        cutoff_draw: int | None = None,
        cutoff_time: pd.Timestamp | None = None,
        strict: bool = False,
        availability_evidence: pd.DataFrame | None = None,
        historical_origins: tuple[pd.Timestamp, ...] | None = None,
    ) -> ForecastInput:
        targets = set(target_columns)
        forbidden = targets & set(registry.names())
        if forbidden:
            raise ValueError(f"target columns registered as features: {sorted(forbidden)}")
        if not history.columns.is_unique or history.empty:
            raise ValueError("empty history or duplicate history columns")
        if (
            not targets
            or len(targets) != len(target_columns)
            or not targets.issubset(history.columns)
        ):
            raise ValueError("invalid target columns")
        blocks = (
            (historical_exogenous, Availability.HISTORICAL),
            (future_exogenous, Availability.FUTURE_KNOWN),
            (static_exogenous, Availability.STATIC),
        )
        supplied: set[str] = set()
        for frame, kind in blocks:
            if frame is None:
                continue
            if frame.empty or not frame.columns.is_unique:
                raise ValueError("empty or duplicate exogenous columns")
            for name in frame.columns:
                if name in targets or name in supplied:
                    raise ValueError("target or duplicate exogenous feature")
                try:
                    spec = registry.get(name)
                except KeyError as exc:
                    raise ValueError(f"unregistered exogenous feature: {name}") from exc
                if spec.availability != kind:
                    raise ValueError(f"incorrect availability class: {name}")
                if frame[name].isna().any():
                    raise ValueError(f"missing exogenous value: {name}")
                if pd.api.types.is_numeric_dtype(frame[name]):
                    if not np.isfinite(frame[name].to_numpy(dtype=float)).all():
                        raise ValueError(f"nonfinite exogenous value: {name}")
                supplied.add(name)
        if historical_exogenous is not None and not history.index.equals(
            historical_exogenous.index
        ):
            raise ValueError("historical exogenous index mismatch")
        if strict:
            if (
                not isinstance(cutoff_time, pd.Timestamp)
                or pd.isna(cutoff_time)
                or cutoff_time.tzinfo is None
            ):
                raise ValueError("strict input requires timezone-aware cutoff")
            if len(target_columns) != 1:
                raise ValueError("strict input requires one target series")
            if supplied:
                if availability_evidence is None:
                    raise ValueError("missing feature availability evidence")
                _validate_availability(
                    blocks, availability_evidence, cutoff_time, historical_origins
                )
            if any(
                registry.get(name).required and name not in supplied for name in registry.names()
            ):
                raise ValueError("missing required exogenous feature")
        feature_columns = tuple(sorted(supplied))
        manifest = registry.manifest()
        exogenous_hash = stable_hash(
            {kind.value: None if frame is None else frame_hash(frame) for frame, kind in blocks}
            | {
                "availability": None
                if availability_evidence is None
                else frame_hash(availability_evidence),
                "historical_origins": historical_origins,
            }
        )
        return cls(
            history=history.copy(),
            historical_exogenous=None
            if historical_exogenous is None
            else historical_exogenous.copy(),
            future_exogenous=None if future_exogenous is None else future_exogenous.copy(),
            static_exogenous=None if static_exogenous is None else static_exogenous.copy(),
            feature_columns=feature_columns,
            target_columns=target_columns,
            cutoff_draw=cutoff_draw,
            cutoff_time=cutoff_time,
            feature_set_hash=str(manifest["feature_set_hash"]),
            source_data_hash=frame_hash(history),
            exogenous_hash=exogenous_hash,
            strict=strict,
        )

    def manifest(self) -> dict[str, object]:
        return {
            "feature_columns": list(self.feature_columns),
            "target_columns": list(self.target_columns),
            "cutoff_draw": self.cutoff_draw,
            "cutoff_time": None if self.cutoff_time is None else self.cutoff_time.isoformat(),
            "feature_set_hash": self.feature_set_hash,
            "source_data_hash": self.source_data_hash,
            "exogenous_hash": self.exogenous_hash,
            "strict": self.strict,
            "protocol_hash": protocol_hash(
                feature_manifest={
                    "feature_columns": self.feature_columns,
                    "feature_set_hash": self.feature_set_hash,
                    "strict": self.strict,
                },
                cutoff={"draw": self.cutoff_draw, "time": self.cutoff_time},
                transforms=["availability_checked" if self.strict else "legacy_unattested"],
            ),
        }


def _validate_availability(
    blocks: tuple[tuple[pd.DataFrame | None, Availability], ...],
    evidence: pd.DataFrame,
    cutoff: pd.Timestamp,
    historical_origins: tuple[pd.Timestamp, ...] | None = None,
) -> None:
    """Validate caller-provided per-cell availability, not independent attestation."""
    required = {"block", "row", "feature", "available_at"}
    if not evidence.columns.is_unique or set(evidence.columns) != required:
        raise ValueError("invalid availability evidence schema")
    expected = {
        (kind.value, row, name)
        for frame, kind in blocks
        if frame is not None
        for row in range(len(frame))
        for name in frame.columns
    }
    historical = next((frame for frame, kind in blocks if kind == Availability.HISTORICAL), None)
    if historical_origins is not None:
        if historical is None or len(historical_origins) != len(historical):
            raise ValueError("historical origins length mismatch")
        if any(
            not isinstance(v, pd.Timestamp) or pd.isna(v) or v.tzinfo is None or v > cutoff
            for v in historical_origins
        ):
            raise ValueError("invalid historical row origin")
        if any(a >= b for a, b in zip(historical_origins, historical_origins[1:], strict=False)):
            raise ValueError("historical origins must be strictly increasing")
    seen = set()
    for item in evidence.itertuples(index=False):
        key = (item.block, item.row, item.feature)
        if key in seen or key not in expected:
            raise ValueError("duplicate or unexpected availability evidence")
        stamp = item.available_at
        bound = cutoff
        if item.block == "historical" and historical_origins is not None:
            if type(item.row) is not int:
                raise ValueError("invalid evidence row index")
            bound = historical_origins[item.row]
        if (
            not isinstance(stamp, pd.Timestamp)
            or pd.isna(stamp)
            or stamp.tzinfo is None
            or stamp > bound
        ):
            raise ValueError("unknown or future feature availability")
        seen.add(key)
    if seen != expected:
        raise ValueError("incomplete availability evidence")
