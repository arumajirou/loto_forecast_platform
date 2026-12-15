from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from loto.game.geometry import geometry_for, known_games
from loto.probabilistic.dataset import bundle_from_frame, load_dataset


def valid_frame(game: str) -> pd.DataFrame:
    geometry = geometry_for(game)
    if geometry.family == "digits":
        values = [0] * (geometry.positions - 1) + [7]
    elif game == "bingo5":
        values = list(range(1, 41, 5))
    else:
        values = list(range(1, geometry.positions + 1))
    return pd.DataFrame(
        {col: [value] for col, value in zip(geometry.column_names(), values, strict=True)}
    )


@pytest.mark.parametrize("game", known_games())
def test_fraction_rejected_for_every_game(game: str) -> None:
    frame = valid_frame(game)
    column = frame.columns[0]
    frame[column] = frame[column].astype(float) + 0.25
    with pytest.raises(ValueError):
        bundle_from_frame(frame, game=game)


@pytest.mark.parametrize("game", known_games())
def test_valid_values_and_input_preserved(game: str) -> None:
    frame = valid_frame(game)
    original = frame.copy(deep=True)
    result = bundle_from_frame(frame, game=game)
    np.testing.assert_array_equal(result.values, frame.to_numpy())
    assert np.issubdtype(result.values.dtype, np.integer)
    pd.testing.assert_frame_equal(frame, original)
    if game.startswith("numbers"):
        assert result.joint_tokens == ("0" * (result.geometry.positions - 1) + "7",)


@pytest.mark.parametrize(
    "bad",
    [
        True,
        np.bool_(False),
        0.9,
        -0.25,
        "0.000000000000000000001",
        Decimal("0.5"),
        float("inf"),
        float("nan"),
        None,
        complex(0, 1),
        "x",
        "0_0",
        2**100,
        pd.Timestamp("2026-01-01"),
        np.timedelta64(1, "ns"),
    ],
)
def test_invalid_digit_scalar_rejected(bad: object) -> None:
    frame = valid_frame("numbers3").astype(object)
    frame.loc[0, "d1"] = bad
    with pytest.raises(ValueError):
        bundle_from_frame(frame, game="numbers3")


@pytest.mark.parametrize("value", [0, 0.0, "00", "0.0", np.int64(0), Decimal("0.00")])
def test_exact_integer_representations(value: object) -> None:
    frame = valid_frame("numbers3").astype(object)
    frame.loc[0, "d1"] = value
    assert bundle_from_frame(frame, game="numbers3").joint_tokens == ("007",)


def test_verified_draw_order_must_not_truncate() -> None:
    frame = valid_frame("mini")
    columns = tuple(f"o{i}" for i in range(1, 6))
    for col, value in zip(columns, [5, 3, 1, 4, 2], strict=True):
        frame[col] = value
    valid = bundle_from_frame(
        frame, game="mini", draw_order_columns=columns, draw_order_verified=True
    )
    assert valid.draw_order is not None
    assert valid.draw_order.tolist() == [[5, 3, 1, 4, 2]]
    frame[columns[0]] = 5.25
    with pytest.raises(ValueError):
        bundle_from_frame(
            frame, game="mini", draw_order_columns=columns, draw_order_verified=True
        )


def test_duplicate_case_insensitive_labels_rejected() -> None:
    frame = valid_frame("numbers3").assign(D1=1)
    with pytest.raises(ValueError, match="ambiguous"):
        bundle_from_frame(frame, game="numbers3")


def test_csv_integral_values_and_leading_zeros(tmp_path: Path) -> None:
    path = tmp_path / "digits.csv"
    path.write_text("draw_no,d1,d2,d3\n1,00,0,7.0\n", encoding="utf-8")
    assert load_dataset(path, "numbers3").joint_tokens == ("007",)
    path.write_text("draw_no,d1,d2,d3\n1,0.5,0,7\n", encoding="utf-8")
    with pytest.raises(ValueError):
        load_dataset(path, "numbers3")


def test_legacy_numeric_column_fallback_preserved() -> None:
    frame = valid_frame("numbers3").set_axis(["first", "second", "third"], axis=1)
    assert bundle_from_frame(frame, game="numbers3").joint_tokens == ("007",)


@pytest.mark.parametrize("encoding", ["utf-8-sig", "cp932"])
def test_csv_preserves_exact_decimal_spelling(tmp_path: Path, encoding: str) -> None:
    path = tmp_path / "digits.csv"
    path.write_text("draw_no,d1,d2,d3,備考\n001,0,0,7,正常\n", encoding=encoding)
    bundle = load_dataset(path, "numbers3")
    assert bundle.draw_ids == ("001",)
    assert bundle.joint_tokens == ("007",)
    path.write_text("draw_no,d1,d2,d3\n001,0,0,7.00000000000000000001\n",
                    encoding=encoding)
    with pytest.raises(ValueError):
        load_dataset(path, "numbers3")


def test_same_size_csv_changes_content_identity(tmp_path: Path) -> None:
    path = tmp_path / "digits.csv"
    path.write_text("draw_no,d1,d2,d3\n1,0,0,7\n")
    first = load_dataset(path, "numbers3")
    path.write_text("draw_no,d1,d2,d3\n1,0,0,8\n")
    second = load_dataset(path, "numbers3")
    assert first.data_version != second.data_version


@pytest.mark.parametrize("ids", [["1", "1"], ["1", ""], ["1", None]])
def test_invalid_draw_identity(ids: list[object]) -> None:
    frame = pd.concat([valid_frame("numbers3")] * 2, ignore_index=True)
    frame["draw_no"] = ids
    with pytest.raises(ValueError, match="draw ID"):
        bundle_from_frame(frame, game="numbers3")


def test_ambiguous_named_target_groups() -> None:
    frame = valid_frame("numbers3").assign(n1=1, n2=2, n3=3)
    with pytest.raises(ValueError, match="ambiguous target"):
        bundle_from_frame(frame, game="numbers3")


def test_ambiguous_numeric_target_groups() -> None:
    frame = valid_frame("numbers3").set_axis(["a", "b", "c"], axis=1).assign(extra=1)
    with pytest.raises(ValueError, match="ambiguous numeric"):
        bundle_from_frame(frame, game="numbers3")


def test_duplicate_csv_header(tmp_path: Path) -> None:
    path = tmp_path / "digits.csv"
    path.write_text("d1,d2,d3,d1\n0,0,7,1\n")
    with pytest.raises(ValueError, match="ambiguous CSV"):
        load_dataset(path, "numbers3")


def test_empty_frame_rejected() -> None:
    with pytest.raises(ValueError, match="empty dataset"):
        bundle_from_frame(valid_frame("numbers3").iloc[:0], game="numbers3")
