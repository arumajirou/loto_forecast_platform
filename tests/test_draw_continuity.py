"""T-5171 (issue 497): cross-draw continuity checks in the six-game quality gate."""

from __future__ import annotations

import inspect

import pandas as pd
import pytest

from loto.data import integrated
from loto.data.lotteries import LotterySpec

GAMES = ("mini", "loto6", "loto7", "bingo5", "numbers3", "numbers4")
# 2026-01-01 is a Thursday, so these are Fridays (pandas dayofweek 4).
FRIDAYS = [
    "2026-01-02",
    "2026-01-09",
    "2026-01-16",
    "2026-01-23",
    "2026-01-30",
    "2026-02-06",
    "2026-02-13",
    "2026-02-20",
    "2026-02-27",
    "2026-03-06",
    "2026-03-13",
]


def spec(game: str, weekdays: tuple[int, ...] = ()) -> LotterySpec:
    if game.startswith("numbers"):
        return LotterySpec(
            game,
            game,
            "https://example.invalid",
            "numbers",
            digits_count=int(game[-1]),
            number_min=0,
            number_max=9,
            draw_weekdays=weekdays,
        )
    count, maximum = {
        "mini": (5, 31),
        "loto6": (6, 43),
        "loto7": (7, 37),
        "bingo5": (8, 40),
    }[game]
    return LotterySpec(
        game,
        game,
        "https://example.invalid",
        "bingo5" if game == "bingo5" else "lotto",
        main_count=count,
        number_max=maximum,
        draw_weekdays=weekdays,
    )


def frame(game: str, draw_nos: list[int], dates: list[str]) -> pd.DataFrame:
    s = spec(game)
    prefix = "d" if s.kind == "numbers" else "n"
    count = s.digits_count or s.main_count or 0
    values = [0] * count if prefix == "d" else list(range(1, count + 1))
    if game == "bingo5":
        values = list(range(1, 41, 5))
    cols: dict[str, list[object]] = {"draw_no": draw_nos, "draw_date": dates}
    for i, value in enumerate(values, 1):
        cols[f"{prefix}{i}"] = [value] * len(draw_nos)
    return pd.DataFrame(cols)


def status(game: str) -> str:
    report = integrated._quality_report(frame(game, [1, 2, 3], FRIDAYS[:3]), spec(game))
    return str(report["status"])


def test_missing_draw_numbers_fail_and_list_them() -> None:
    draw_nos = [1, 2, 3, 4, 5, 16, 17, 18, 19, 20, 21]
    report = integrated._quality_report(frame("mini", draw_nos, FRIDAYS), spec("mini"))
    assert report["status"] == "FAIL"
    assert report["missing_draw_nos"] == list(range(6, 16))


def test_newest_first_without_draw_no_column_fails_order_mismatch() -> None:
    # parser.py L182 derives draw_no 1..N from the top row, so a newest-first
    # file ends up with draw_no increasing while dates descend.
    dates = ["2026-01-16", "2026-01-09", "2026-01-02", "2025-12-26"]
    report = integrated._quality_report(frame("mini", [1, 2, 3, 4], dates), spec("mini"))
    assert report["status"] == "FAIL"
    assert report["order_mismatch_draw_nos"] == [1, 2, 3, 4]


def test_future_draw_date_fails_and_lists_the_draw() -> None:
    dates = ["2026-01-02", "2026-01-09", "2099-01-01"]
    report = integrated._quality_report(frame("loto6", [1, 2, 3], dates), spec("loto6"))
    assert report["status"] == "FAIL"
    assert report["future_date_draw_nos"] == [3]


def test_swapped_adjacent_dates_fail_and_list_them() -> None:
    dates = ["2026-01-02", "2026-01-09", "2026-01-23", "2026-01-16"]
    report = integrated._quality_report(frame("mini", [1, 2, 3, 4], dates), spec("mini"))
    assert report["status"] == "FAIL"
    assert report["order_mismatch_draw_nos"] == [3, 4]


def test_duplicate_dates_fail_and_list_them() -> None:
    dates = ["2026-01-02", "2026-01-02", "2026-01-09"]
    report = integrated._quality_report(frame("mini", [1, 2, 3], dates), spec("mini"))
    assert report["status"] == "FAIL"
    assert report["duplicate_date_draw_nos"] == [1, 2]


def test_unusual_weekdays_warn_and_correct_data_passes_for_six_games() -> None:
    good = integrated._quality_report(frame("mini", [1, 2, 3], FRIDAYS[:3]), spec("mini", (4,)))
    assert good["status"] == "PASS"
    assert good["weekday_mismatch_draw_nos"] == []
    bad = integrated._quality_report(frame("mini", [1, 2, 3], FRIDAYS[:3]), spec("mini", (5,)))
    assert bad["status"] == "PASS"
    assert bad["weekday_mismatch_draw_nos"] == [1, 2, 3]
    assert [status(g) for g in GAMES] == ["PASS"] * 6


def test_exceptions_need_a_reason_and_cannot_disable_all_checks() -> None:
    params = inspect.signature(integrated._quality_report).parameters
    assert not any(word in name for name in params for word in ("disable", "skip", "off"))
    broken = frame("mini", [1, 2, 3, 5], FRIDAYS[:4])
    exempt = integrated._quality_report(
        broken, spec("mini"), exceptions=[{"draw_no": 4, "reason": "venue closed"}]
    )
    assert exempt["status"] == "PASS"
    unrelated = integrated._quality_report(
        broken, spec("mini"), exceptions=[{"draw_no": 5, "reason": "unrelated"}]
    )
    assert unrelated["status"] == "FAIL"
    assert unrelated["missing_draw_nos"] == [4]
    with pytest.raises(ValueError, match="reason"):
        integrated._quality_report(broken, spec("mini"), exceptions=[{"draw_no": 4}])
