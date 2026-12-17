from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest

from loto.data.lotteries import LotterySpec
from loto.data.parser import normalize_raw_dataframe, parse_file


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


def packed(value: object) -> pd.DataFrame:
    return pd.DataFrame({"draw_no": [1], "date": ["2026-01-01"], "digits": [value]})


@pytest.mark.parametrize("game", ["mini", "loto6", "loto7", "bingo5"])
@pytest.mark.parametrize("bad", [-1, 1.25, "1x", "1,2"])
def test_bad_main_result(game: str, bad: object) -> None:
    s = spec(game)
    frame = pd.DataFrame(
        {
            "draw_no": [1],
            "date": ["2026-01-01"],
            **{f"n{i}": [i] for i in range(1, (s.main_count or 0) + 1)},
        }
    )
    frame["n1"] = bad
    with pytest.raises(ValueError, match="result integer"):
        normalize_raw_dataframe(frame, s, s.url)


@pytest.mark.parametrize("game", ["numbers3", "numbers4"])
@pytest.mark.parametrize("bad", [-7, 7.25, "x7", "1,2", "12345", ""])
def test_bad_packed_result(game: str, bad: object) -> None:
    s = spec(game)
    with pytest.raises(ValueError):
        normalize_raw_dataframe(packed(bad), s, s.url)


@pytest.mark.parametrize(
    "game, value, expected",
    [
        ("numbers3", "007", [0, 0, 7]),
        ("numbers4", "0009", [0, 0, 0, 9]),
        ("numbers3", 7.0, [0, 0, 7]),
        ("numbers4", 9, [0, 0, 0, 9]),
        ("numbers3", "\uff10\uff10\uff17", [0, 0, 7]),
    ],
)
def test_packed_zero_preserved(game: str, value: object, expected: list[int]) -> None:
    s = spec(game)
    frame = packed(value)
    original = frame.copy(deep=True)
    out = normalize_raw_dataframe(frame, s, s.url)
    cols = [f"d{i}" for i in range(1, len(expected) + 1)]
    assert out[cols].iloc[0].tolist() == expected
    assert [str(out[c].dtype) for c in cols] == ["Int64"] * len(cols)
    pd.testing.assert_frame_equal(frame, original)


@pytest.mark.parametrize("bad", [-1, 1.5, 10, "x1"])
def test_bad_explicit_digit(bad: object) -> None:
    s = spec("numbers3")
    frame = pd.DataFrame(
        {
            "draw_no": [1],
            "date": ["2026-01-01"],
            "d1": [bad],
            "d2": [0],
            "d3": [7],
        }
    )
    with pytest.raises(ValueError):
        normalize_raw_dataframe(frame, s, s.url)


@pytest.mark.parametrize("encoding", ["utf-8-sig", "cp932"])
def test_csv_compatibility(tmp_path: Path, encoding: str) -> None:
    s = spec("numbers3")
    path = tmp_path / "data.csv"
    pd.DataFrame(
        {
            "\u56de\u53f7": [1],
            "\u62bd\u9078\u65e5": ["2026-01-01"],
            "\u62bd\u9078\u6570\u5b57": ["007"],
        }
    ).to_csv(path, index=False, encoding=encoding)
    out, _ = parse_file(path, s)
    assert out[["d1", "d2", "d3"]].iloc[0].tolist() == [0, 0, 7]


def test_missing_packed_value_remains_missing() -> None:
    s = spec("numbers3")
    out = normalize_raw_dataframe(packed(None), s, s.url)
    assert out[["d1", "d2", "d3"]].isna().all().all()


@pytest.mark.parametrize("encoding", ["utf-8-sig", "cp932"])
@pytest.mark.parametrize(
    "columns, values",
    [
        ("d1,d2,d3", "1.00000000000000000001,0,7"),
        ("digits", "7.00000000000000000001"),
        ("d1,d2,d3", "1e0,0,7"),
    ],
)
def test_csv_rejects_noninteger_lexemes(
    tmp_path: Path, encoding: str, columns: str, values: str
) -> None:
    path = tmp_path / "data.csv"
    path.write_text(f"draw_no,draw_date,{columns}\n1,2026-01-01,{values}\n", encoding=encoding)
    with pytest.raises(ValueError, match="invalid result integer"):
        parse_file(path, spec("numbers3"))


def test_csv_legal_integral_lexemes_and_missing_values(tmp_path: Path) -> None:
    path = tmp_path / "data.csv"
    path.write_text("draw_no,date,digits\n1,2026-01-01,007.00\n2,2026-01-02,\n")
    out, _ = parse_file(path, spec("numbers3"))
    assert out[["d1", "d2", "d3"]].iloc[0].tolist() == [0, 0, 7]
    assert out[["d1", "d2", "d3"]].iloc[1].isna().all()


def test_csv_bonus_lexical_precision(tmp_path: Path) -> None:
    path = tmp_path / "data.csv"
    path.write_text(
        "draw_no,date,n1,n2,n3,n4,n5,bonus1\n1,2026-01-01,1,2,3,4,5,6.00000000000000000001\n"
    )
    s = LotterySpec(
        "mini",
        "mini",
        "https://example.invalid",
        "lotto",
        main_count=5,
        bonus_count=1,
        number_max=31,
    )
    with pytest.raises(ValueError, match="invalid result integer"):
        parse_file(path, s)


def test_compressed_csv_preserves_lexemes(tmp_path: Path) -> None:
    import gzip

    path = tmp_path / "data.csv.gz"
    path.write_bytes(gzip.compress(b"draw_no,date,digits\n1,2026-01-01,007\n"))
    out, _ = parse_file(path, spec("numbers3"))
    assert out[["d1", "d2", "d3"]].iloc[0].tolist() == [0, 0, 7]
    path.write_bytes(gzip.compress(b"draw_no,date,digits\n1,2026-01-01,7.00000000000000001\n"))
    with pytest.raises(ValueError, match="invalid result integer"):
        parse_file(path, spec("numbers3"))
