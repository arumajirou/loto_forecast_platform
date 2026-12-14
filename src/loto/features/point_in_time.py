from __future__ import annotations

from datetime import datetime

import pandas as pd


def point_in_time_join(
    observations: pd.DataFrame,
    features: pd.DataFrame,
    *,
    entity_keys: tuple[str, ...],
    observation_time: str,
    feature_time: str,
) -> pd.DataFrame:
    if not entity_keys:
        raise ValueError("entity_keys must not be empty")
    left = observations.copy()
    right = features.copy()
    left[observation_time] = pd.to_datetime(left[observation_time], utc=True)
    right[feature_time] = pd.to_datetime(right[feature_time], utc=True)
    if right.duplicated([*entity_keys, feature_time]).any():
        raise ValueError("duplicate entity/feature_time rows")
    left = left.sort_values([observation_time, *entity_keys], kind="stable")
    right = right.sort_values([feature_time, *entity_keys], kind="stable")
    joined = pd.merge_asof(
        left,
        right,
        left_on=observation_time,
        right_on=feature_time,
        by=list(entity_keys),
        direction="backward",
        allow_exact_matches=True,
    )
    if (joined[feature_time] > joined[observation_time]).fillna(False).any():
        raise AssertionError("point-in-time violation detected")
    return joined.sort_values(
        [*entity_keys, observation_time], kind="stable"
    ).reset_index(drop=True)


LOTTERY_PIT_KEYS = ("loto", "unique_id", "ts_type", "ds")


def _aware_utc(series: pd.Series) -> pd.Series:
    def convert(value: object) -> pd.Timestamp | None:
        if not isinstance(value, (str, datetime)):
            return None
        try:
            timestamp = pd.Timestamp(value)
            if pd.isna(timestamp) or timestamp.tzinfo is None:
                return None
            return timestamp.tz_convert("UTC")
        except (ValueError, TypeError, OverflowError):
            return None

    return pd.to_datetime(series.map(convert), utc=True, errors="coerce")


def lottery_point_in_time_join(
    observations: pd.DataFrame,
    features: pd.DataFrame,
    *,
    observation_time: str = "origin",
    feature_time: str = "available_at",
) -> pd.DataFrame:
    """Join latest known feature revision for an exact lottery observation key.

    Unparseable or timezone-naive availability is unknown, not evidence of
    availability. Missing or naive observation cutoffs are errors. Preserve
    observation order and do not mutate inputs.
    """
    keys = list(LOTTERY_PIT_KEYS)
    if observation_time == feature_time or {observation_time, feature_time}.intersection(keys):
        raise ValueError("time columns must be distinct from each other and the keys")
    order = "__pit_observation_order__"
    for frame, time in ((observations, observation_time), (features, feature_time)):
        if not frame.columns.is_unique:
            raise ValueError("duplicate column names")
        if not {*keys, time}.issubset(frame.columns):
            raise ValueError("missing full lottery key or time column")
        if frame[keys].isna().any().any():
            raise ValueError("null lottery key")
        if order in frame.columns:
            raise ValueError("reserved PIT order column")
    if (set(observations.columns) & set(features.columns)) - set(keys):
        raise ValueError("non-key column collision")
    left, right = observations.copy(), features.copy()
    left[observation_time] = _aware_utc(left[observation_time])
    if left[observation_time].isna().any():
        raise ValueError("observation cutoff must be timezone-aware")
    right[feature_time] = _aware_utc(right[feature_time])
    right = right.loc[right[feature_time].notna()].copy()
    if left.duplicated([*keys, observation_time]).any():
        raise ValueError("duplicate observation key/cutoff")
    if right.duplicated([*keys, feature_time]).any():
        raise ValueError("duplicate feature key/availability")
    left[order] = range(len(left))
    left = left.sort_values([observation_time, *keys], kind="stable")
    right = right.sort_values([feature_time, *keys], kind="stable")
    result = pd.merge_asof(
        left,
        right,
        left_on=observation_time,
        right_on=feature_time,
        by=keys,
        direction="backward",
        allow_exact_matches=True,
    )
    if (result[feature_time] > result[observation_time]).any():
        raise AssertionError("point-in-time violation detected")
    return result.sort_values(order, kind="stable").drop(columns=order).reset_index(drop=True)
