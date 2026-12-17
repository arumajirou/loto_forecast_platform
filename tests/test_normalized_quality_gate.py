from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
import pytest

from loto.data import integrated
from loto.data.lotteries import LotterySpec


def spec(game: str) -> LotterySpec:
    if game.startswith("numbers"):
        return LotterySpec(
            game,
            game,
            "https://example.invalid",
            "numbers",
            digits_count=int(game[-1]),
            number_min=0,
            number_max=9,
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
    )


def valid_frame(game: str) -> pd.DataFrame:
    s = spec(game)
    prefix = "d" if s.kind == "numbers" else "n"
    count = s.digits_count or s.main_count or 0
    values = [0] * count if prefix == "d" else list(range(1, count + 1))
    if game == "bingo5":
        values = list(range(1, 41, 5))
    return pd.DataFrame(
        {
            "draw_no": [1],
            "draw_date": ["2026-01-01"],
            **{f"{prefix}{i}": [v] for i, v in enumerate(values, 1)},
        }
    )


@pytest.mark.parametrize("game", ["mini", "loto6", "loto7", "bingo5", "numbers3", "numbers4"])
def test_all_games_valid_and_missing_column(game: str) -> None:
    frame = valid_frame(game)
    assert integrated._quality_report(frame, spec(game))["status"] == "PASS"
    assert integrated._quality_report(frame.iloc[:, :-1], spec(game))["status"] == "FAIL"


@pytest.mark.parametrize("game", ["numbers3", "numbers4"])
@pytest.mark.parametrize("bad", [None, -1, 10, 1.25, float("inf"), "x", True])
def test_bad_digit_rejected(game: str, bad: object) -> None:
    frame = valid_frame(game)
    frame["d1"] = bad
    assert integrated._quality_report(frame, spec(game))["status"] == "FAIL"


@pytest.mark.parametrize("bad", [1.25, True])
def test_noninteger_main_rejected(bad: object) -> None:
    frame = valid_frame("mini")
    frame["n1"] = bad
    assert integrated._quality_report(frame, spec("mini"))["status"] == "FAIL"


def test_position_order_and_extra_columns_rejected() -> None:
    frame = valid_frame("mini")
    assert (
        integrated._quality_report(
            frame[["draw_no", "draw_date", "n2", "n1", "n3", "n4", "n5"]], spec("mini")
        )["status"]
        == "FAIL"
    )
    assert integrated._quality_report(frame.assign(n6=6), spec("mini"))["status"] == "FAIL"


def test_failure_preserves_existing_csv_and_quality(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    game = "mini"
    s = spec(game)
    monkeypatch.setattr(integrated, "get_lottery_spec", lambda _: s)
    out = tmp_path / "out"
    normalized = out / "normalized"
    normalized.mkdir(parents=True)
    csv = normalized / "mini.csv"
    quality = normalized / "mini.quality.json"
    csv.write_bytes(b"previous valid csv\n")
    quality.write_bytes(b'{"status":"PASS"}\n')
    raw = tmp_path / "raw.csv"
    invalid = valid_frame(game)
    invalid["n1"] = 99
    invalid.to_csv(raw, index=False)
    for run in ("bad-1", "bad-2"):
        with pytest.raises(ValueError, match="normalized data quality failed"):
            integrated.acquire_and_build(game=game, output_dir=out, source_file=raw, run_id=run)
        assert csv.read_bytes() == b"previous valid csv\n"
        assert quality.read_bytes() == b'{"status":"PASS"}\n'
    failures = list((out / "manifests").glob("parse_validate.quality.*.failed.json"))
    assert len(failures) == 2
    records = [json.loads(p.read_text()) for p in failures]
    assert {record["run_id"] for record in records} == {"bad-1", "bad-2"}
    assert all(record["status"] == "FAIL" for record in records)
    stage = json.loads((out / "manifests" / "parse_validate.json").read_text())
    assert stage["status"] == "FAILED"


def test_duplicate_position_rejected() -> None:
    frame = valid_frame("mini")
    frame = pd.concat([frame, frame[["n1"]]], axis=1)
    assert integrated._quality_report(frame, spec("mini"))["status"] == "FAIL"


def test_missing_digit_never_publishes_first_csv(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    game = "numbers3"
    monkeypatch.setattr(integrated, "get_lottery_spec", lambda _: spec(game))
    raw = tmp_path / "raw.csv"
    frame = valid_frame(game)
    frame["d1"] = None
    frame.to_csv(raw, index=False)
    out = tmp_path / "out"
    with pytest.raises(ValueError, match="normalized data quality failed"):
        integrated.acquire_and_build(game=game, output_dir=out, source_file=raw)
    assert not (out / "normalized" / "numbers3.csv").exists()
    assert not (out / "normalized" / "numbers3.quality.json").exists()


def test_valid_input_published_before_feature_stage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    game = "numbers4"
    monkeypatch.setattr(integrated, "get_lottery_spec", lambda _: spec(game))
    raw = tmp_path / "raw.csv"
    valid_frame(game).to_csv(raw, index=False)
    out = tmp_path / "out"

    def stop_after_publish(*args: object, **kwargs: object) -> None:
        frame = pd.read_csv(out / "normalized" / "numbers4.csv")
        assert frame[["d1", "d2", "d3", "d4"]].iloc[0].tolist() == [0, 0, 0, 0]
        quality = json.loads((out / "normalized" / "numbers4.quality.json").read_text())
        assert quality["status"] == "PASS"
        raise RuntimeError("fixture stops before feature generation")

    monkeypatch.setattr(integrated, "make_draw_features", stop_after_publish)
    with pytest.raises(RuntimeError, match="fixture stops before feature generation"):
        integrated.acquire_and_build(game=game, output_dir=out, source_file=raw)
    stage = json.loads((out / "manifests" / "parse_validate.json").read_text())
    assert stage["status"] == "SUCCEEDED"


@pytest.mark.parametrize("slot", range(1, 9))
def test_bingo5_rejects_illegal_section(slot: int) -> None:
    frame = valid_frame("bingo5")
    original = frame.copy(deep=True)
    assert integrated._quality_report(frame, spec("bingo5"))["status"] == "PASS"
    pd.testing.assert_frame_equal(frame, original)
    frame[f"n{slot}"] = 6 if slot == 1 else 1
    assert integrated._quality_report(frame, spec("bingo5"))["status"] == "FAIL"


def test_bingo5_invalid_section_preserves_normalized_artifacts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    game = "bingo5"
    monkeypatch.setattr(integrated, "get_lottery_spec", lambda _: spec(game))
    out = tmp_path / "out"
    normalized = out / "normalized"
    normalized.mkdir(parents=True)
    csv = normalized / "bingo5.csv"
    quality = normalized / "bingo5.quality.json"
    csv.write_bytes(b"previous valid csv\n")
    quality.write_bytes(b'{"status":"PASS"}\n')
    raw = tmp_path / "raw.csv"
    invalid = valid_frame(game).assign(n1=6, n2=7)
    invalid.to_csv(raw, index=False)
    original = raw.read_bytes()
    with pytest.raises(ValueError, match="normalized data quality failed"):
        integrated.acquire_and_build(game=game, output_dir=out, source_file=raw)
    assert csv.read_bytes() == b"previous valid csv\n"
    assert quality.read_bytes() == b'{"status":"PASS"}\n'
    assert raw.read_bytes() == original
    assert not (out / "features" / "normalized_draws.csv").exists()
