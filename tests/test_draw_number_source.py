"""T-5172 (issue 497): a missing draw-number column fails unless derivation is allowed."""

from __future__ import annotations

from pathlib import Path

import pytest

from loto.data.lotteries import LotterySpec
from loto.data.parser import parse_file

SPEC = LotterySpec(
    key="mini",
    display_name="mini",
    url="https://example.invalid/mini",
    kind="selection",
    main_count=5,
    number_max=37,
)

# Newest-first rows, no draw-number column.
NO_DRAW_CSV = "抽選日,num1,num2,num3,num4,num5\n2026-01-12,6,7,8,9,10\n2026-01-05,1,2,3,4,5\n"


def _write(tmp_path: Path, name: str, text: str) -> Path:
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


def test_missing_draw_number_column_raises_by_default(tmp_path: Path) -> None:
    path = _write(tmp_path, "missing.csv", NO_DRAW_CSV)
    with pytest.raises(ValueError, match="draw_no"):
        parse_file(path, SPEC)


def test_allowed_derivation_sorts_by_date_and_records_source(tmp_path: Path) -> None:
    path = _write(tmp_path, "derivable.csv", NO_DRAW_CSV)
    frame, _meta = parse_file(path, SPEC, allow_derived_draw_no=True)
    assert frame["draw_no"].tolist() == [1, 2]
    assert frame["draw_date"].tolist() == ["2026-01-05", "2026-01-12"]
    assert frame["n1"].tolist() == [1, 6]
    assert set(frame["draw_no_source"]) == {"derived_from_date"}


def test_newest_first_file_with_numbers_is_sorted(tmp_path: Path) -> None:
    csv = (
        "回号,抽選日,num1,num2,num3,num4,num5\n"
        "10,2026-01-12,11,12,13,14,15\n"
        "9,2026-01-05,6,7,8,9,10\n"
        "8,2025-12-29,1,2,3,4,5\n"
    )
    path = _write(tmp_path, "newest_first.csv", csv)
    frame, _meta = parse_file(path, SPEC)
    assert frame["draw_no"].tolist() == [8, 9, 10]
    assert frame["draw_date"].tolist() == ["2025-12-29", "2026-01-05", "2026-01-12"]
    assert frame["n1"].tolist() == [1, 6, 11]
