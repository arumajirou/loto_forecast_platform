"""Row-wise causal reference feature generation on a single ordered series."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from loto.features.causal_window import WindowFeatureConfig
from loto.features.hash import stable_hash
from loto.features.registry import FeatureRegistry


@dataclass(frozen=True)
class CausalFeatureBatch:
    features: pd.DataFrame
    targets: pd.DataFrame
    evidence: pd.DataFrame
    row_origins: tuple[pd.Timestamp, ...]
    source_hash: str


def build_causal_window_batch(
    history: pd.DataFrame,
    *,
    series_id: tuple[str, str, str],
    registry: FeatureRegistry,
    config: WindowFeatureConfig,
    start: int,
    stop: int,
) -> CausalFeatureBatch:
    """Generate features only from observations available at each row's origin.

    Required columns: ds, y, available_at, origin. All timestamp columns must
    already contain timezone-aware timestamps. No implicit imputation or sorting.
    """
    required = {"ds", "y", "available_at", "origin"}
    if not history.columns.is_unique or not required.issubset(history.columns):
        raise ValueError("missing or duplicate causal source columns")
    if len(series_id) != 3 or not all(isinstance(v, str) and v.strip() for v in series_id):
        raise ValueError("invalid series identity")
    if (
        type(start) is not int
        or type(stop) is not int
        or not config.window <= start < stop <= len(history)
    ):
        raise ValueError("invalid causal batch bounds")
    # Slice before reading values or timestamps, including future holdout rows.
    source = history.iloc[:stop].copy()
    for column in ("ds", "available_at", "origin"):
        if any(
            not isinstance(v, pd.Timestamp) or pd.isna(v) or v.tzinfo is None
            for v in source[column]
        ):
            raise ValueError("timezone-aware causal timestamps required")
        source[column] = pd.to_datetime(source[column], utc=True)
    if not source.ds.is_monotonic_increasing or not source.ds.is_unique:
        raise ValueError("series timestamps must be strictly increasing")
    if (source.available_at < source.ds).any():
        raise ValueError("observation published before event")
    if (source.origin >= source.ds).any():
        raise ValueError("origin must precede target event")
    values = source.y.to_numpy()
    rows = []
    evidence: list[dict[str, object]] = []
    origins = []
    for index in range(start, stop):
        origin = source.origin.iloc[index]
        # The reference extractor validates its entire prefix.
        known = source.available_at.iloc[:index]
        if (known > origin).any():
            raise ValueError("historical observation unavailable at row origin")
        row = config.extract(values, target_index=index)
        rows.append(row)
        origins.append(origin)
        latest = known.max()
        evidence.extend(
            {"block": "historical", "row": index - start, "feature": name, "available_at": latest}
            for name in row
        )
    features = pd.DataFrame(rows)
    targets = source.iloc[start:stop][["ds", "y"]].reset_index(drop=True)
    if not np.isfinite(features.to_numpy(dtype=float)).all():
        raise ValueError("nonfinite causal features")
    config.register(registry)
    return CausalFeatureBatch(
        features,
        targets,
        pd.DataFrame(evidence),
        tuple(origins),
        stable_hash(
            {"series": series_id, "rows": source[list(sorted(required))].to_dict("records")}
        ),
    )
