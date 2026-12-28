"""T-5174 (issue 497): occurrence features gain incl-current columns; old ones stay."""

from __future__ import annotations

import pandas as pd

from loto.data.lotteries import LotterySpec
from loto.features.legacy import make_occurrence_features

SPEC = LotterySpec(
    key="tiny",
    display_name="Tiny",
    url="http://example.invalid",
    kind="selection",
    main_count=1,
    number_min=1,
    number_max=3,
)
NEW_COLUMNS = (
    "freq_last_2_incl_current",
    "seen_last_2_incl_current",
    "gap_since_seen_incl_current",
)


def _frame(numbers: list[int]) -> pd.DataFrame:
    dates = ["2026-01-01", "2026-01-08", "2026-01-15", "2026-01-22"]
    return pd.DataFrame(
        {
            "draw_no": list(range(1, len(numbers) + 1)),
            "draw_date": dates[: len(numbers)],
            "n1": numbers,
        }
    )


def _rows_for_one(out: pd.DataFrame, column: str, count: int = 4) -> list[object]:
    rows = out[out["candidate_number"] == 1].head(count)
    assert len(rows) == count
    return rows[column].tolist()


def test_incl_current_frequency_and_gap_match_hand_calculated_values() -> None:
    out = make_occurrence_features(_frame([3, 1, 3, 3]), SPEC, windows=[2])
    assert _rows_for_one(out, "freq_last_2_incl_current") == [0, 1, 1, 0]
    assert _rows_for_one(out, "seen_last_2_incl_current") == [0, 1, 1, 0]
    gaps = _rows_for_one(out, "gap_since_seen_incl_current")
    assert pd.isna(gaps[0])
    assert gaps[1:] == [0, 1, 2]


def test_old_columns_keep_their_values() -> None:
    out = make_occurrence_features(_frame([3, 1, 3, 3]), SPEC, windows=[2])
    assert _rows_for_one(out, "freq_last_2") == [0, 0, 1, 1]
    assert _rows_for_one(out, "seen_last_2") == [0, 0, 1, 1]
    assert _rows_for_one(out, "hit_current") == [0, 1, 0, 0]
    gaps = _rows_for_one(out, "gap_since_seen")
    assert pd.isna(gaps[0])
    assert pd.isna(gaps[1])
    assert gaps[2:] == [1, 2]
    hits = _rows_for_one(out, "target_hit_next")
    assert hits[:3] == [1, 0, 0]
    assert pd.isna(hits[3])


def test_incl_current_columns_do_not_use_later_draws() -> None:
    full = make_occurrence_features(_frame([3, 1, 3, 1]), SPEC, windows=[2])
    short = make_occurrence_features(_frame([3, 1, 3]), SPEC, windows=[2])
    for column in NEW_COLUMNS:
        assert _rows_for_one(full, column, 3) == _rows_for_one(short, column, 3)
    gaps = _rows_for_one(full, "gap_since_seen_incl_current", 3)
    assert pd.isna(gaps[0])
    assert gaps[1:] == [0, 1]
