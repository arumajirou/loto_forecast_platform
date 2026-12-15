from __future__ import annotations

import pandas as pd
import pytest

from loto.features.point_in_time import lottery_point_in_time_join, point_in_time_join


def frames() -> tuple[pd.DataFrame, pd.DataFrame]:
    obs = pd.DataFrame(
        {
            "loto": ["mini", "loto6", "mini", "mini"],
            "unique_id": ["n1", "n1", "n2", "n1"],
            "ts_type": ["raw", "raw", "raw", "other"],
            "ds": ["2025-01-01"] * 4,
            "origin": [
                "2025-01-03T00:00:00Z",
                "2025-01-02T00:00:00Z",
                "2025-01-03T00:00:00Z",
                "2025-01-03T00:00:00Z",
            ],
        }
    )
    feat = obs.drop(columns="origin").assign(
        available_at=[
            "2025-01-03T09:00:00+09:00",
            "2025-01-01T00:00:00Z",
            "2025-01-04T00:00:00Z",
            "2025-01-02T00:00:00Z",
        ],
        x=[10, 20, 30, 40],
    )
    return obs, feat


def test_legacy_crossing_groups() -> None:
    obs = pd.DataFrame({"id": ["a", "b"], "origin": ["2025-01-03", "2025-01-02"]})
    feat = pd.DataFrame({"id": ["a", "b"], "avail": ["2025-01-03", "2025-01-01"], "x": [3, 1]})
    out = point_in_time_join(
        obs, feat, entity_keys=("id",), observation_time="origin", feature_time="avail"
    )
    assert out.x.tolist() == [3, 1]


def test_legacy_single_group() -> None:
    obs = pd.DataFrame({"id": [1, 1], "at": ["2026-01-02", "2026-01-04"]})
    feat = pd.DataFrame({"id": [1, 1], "known_at": ["2026-01-01", "2026-01-03"], "value": [10, 20]})
    out = point_in_time_join(
        obs, feat, entity_keys=("id",), observation_time="at", feature_time="known_at"
    )
    assert out["value"].tolist() == [10, 20]


def test_exact_boundary_keys_and_order() -> None:
    obs, feat = frames()
    old_obs, old_feat = obs.copy(), feat.copy()
    out = lottery_point_in_time_join(obs, feat)
    assert out.x.iloc[[0, 1, 3]].tolist() == [10, 20, 40]
    assert pd.isna(out.x.iloc[2])
    pd.testing.assert_frame_equal(obs, old_obs)
    pd.testing.assert_frame_equal(feat, old_feat)


def test_future_revision_invariance() -> None:
    obs, feat = frames()
    future = feat.iloc[[0]].assign(available_at="2025-01-04T00:00:00Z", x=999)
    pd.testing.assert_frame_equal(
        lottery_point_in_time_join(obs, feat),
        lottery_point_in_time_join(obs, pd.concat([feat, future], ignore_index=True)),
    )


@pytest.mark.parametrize("bad", ["2025-01-01", None, "invalid", 1])
def test_unknown_availability_not_used(bad: object) -> None:
    obs, feat = frames()
    feat["available_at"] = feat["available_at"].astype(object)
    feat.loc[0, "available_at"] = bad
    assert pd.isna(lottery_point_in_time_join(obs, feat).x.iloc[0])


@pytest.mark.parametrize("bad", ["2025-01-01", None, "invalid", 1])
def test_bad_origin_rejected(bad: object) -> None:
    obs, feat = frames()
    obs["origin"] = obs["origin"].astype(object)
    obs.loc[0, "origin"] = bad
    with pytest.raises(ValueError, match="timezone-aware"):
        lottery_point_in_time_join(obs, feat)


@pytest.mark.parametrize(
    "case",
    ["missing", "null", "duplicate_obs", "duplicate_feature", "collision", "duplicate_columns"],
)
def test_bad_contract(case: str) -> None:
    obs, feat = frames()
    if case == "missing":
        feat = feat.drop(columns="ts_type")
    elif case == "null":
        feat.loc[0, "loto"] = None
    elif case == "duplicate_obs":
        obs = pd.concat([obs, obs.iloc[[0]]])
    elif case == "duplicate_feature":
        feat = pd.concat([feat, feat.iloc[[0]]])
    elif case == "collision":
        obs["x"] = 0
    elif case == "duplicate_columns":
        feat = pd.concat([feat, feat[["x"]]], axis=1)
    with pytest.raises(ValueError):
        lottery_point_in_time_join(obs, feat)


def test_latest_known_revision() -> None:
    obs, feat = frames()
    older = feat.iloc[[0]].assign(available_at="2025-01-01T00:00:00Z", x=1)
    out = lottery_point_in_time_join(obs, pd.concat([feat, older], ignore_index=True))
    assert out.x.iloc[0] == 10


def test_all_unknown() -> None:
    obs, feat = frames()
    feat["available_at"] = None
    assert lottery_point_in_time_join(obs, feat).x.isna().all()


def test_all_six_games_and_ds_isolation() -> None:
    games = ["mini", "loto6", "loto7", "bingo5", "numbers3", "numbers4"]
    obs = pd.DataFrame(
        {
            "loto": games,
            "unique_id": ["n1"] * 6,
            "ts_type": ["raw"] * 6,
            "ds": ["2025-01-01"] * 6,
            "origin": ["2025-01-02T00:00:00Z"] * 6,
        }
    )
    feat = obs.drop(columns="origin").assign(available_at="2025-01-01T00:00:00Z", x=range(6))
    other_ds = feat.assign(ds="2024-12-31", available_at="2025-01-02T00:00:00Z", x=999)
    out = lottery_point_in_time_join(obs, pd.concat([feat, other_ds], ignore_index=True))
    assert out.x.tolist() == list(range(6))


def test_equivalent_timezone_duplicates_rejected() -> None:
    obs, feat = frames()
    duplicate = feat.iloc[[0]].assign(available_at="2025-01-03T00:00:00Z")
    with pytest.raises(ValueError, match="duplicate feature"):
        lottery_point_in_time_join(obs, pd.concat([feat, duplicate], ignore_index=True))


def test_empty_inputs() -> None:
    obs, feat = frames()
    assert lottery_point_in_time_join(obs.iloc[:0], feat).empty
    assert lottery_point_in_time_join(obs, feat.iloc[:0]).x.isna().all()


@pytest.mark.parametrize("column", ["event_time", "ingested_at"])
def test_provenance_after_origin_is_excluded(column: str) -> None:
    obs, feat = frames()
    feat[column] = "2025-01-04T00:00:00Z"
    kwargs = {"event_time": column} if column == "event_time" else {"ingested_time": column}
    assert lottery_point_in_time_join(obs, feat, **kwargs).x.isna().all()


def test_known_future_requires_publication_and_ingestion() -> None:
    obs, feat = frames()
    feat["event_time"] = "2025-02-01T00:00:00Z"
    feat["ingested_at"] = "2025-01-01T00:00:00Z"
    out = lottery_point_in_time_join(
        obs, feat, event_time="event_time", ingested_time="ingested_at", known_future=True
    )
    assert out.x.iloc[[0, 1, 3]].tolist() == [10, 20, 40]
    assert pd.isna(out.x.iloc[2])
    feat["ingested_at"] = "2025-02-01T00:00:00Z"
    assert (
        lottery_point_in_time_join(
            obs, feat, event_time="event_time", ingested_time="ingested_at", known_future=True
        )
        .x.isna()
        .all()
    )


@pytest.mark.parametrize("bad", [None, "2025-01-01", "invalid"])
def test_unknown_ingestion_not_used(bad: object) -> None:
    obs, feat = frames()
    feat["ingested_at"] = bad
    assert lottery_point_in_time_join(obs, feat, ingested_time="ingested_at").x.isna().all()


def test_effective_availability_tie_rejected() -> None:
    obs, feat = frames()
    feat["ingested_at"] = "2025-01-05T00:00:00Z"
    older = feat.iloc[[0]].assign(available_at="2025-01-01T00:00:00Z")
    with pytest.raises(ValueError, match="effective availability"):
        lottery_point_in_time_join(
            obs, pd.concat([feat, older], ignore_index=True), ingested_time="ingested_at"
        )


def test_known_future_without_event_time_rejected() -> None:
    obs, feat = frames()
    with pytest.raises(ValueError, match="explicit event time"):
        lottery_point_in_time_join(obs, feat, known_future=True)
