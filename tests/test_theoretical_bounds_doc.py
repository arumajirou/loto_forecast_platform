"""T-5005 (issue 480): docs/THEORETICAL_BOUNDS.md must equal the code."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType

import pytest

from loto.evaluation.theory_general import bounds_table

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "render_theoretical_bounds.py"
DOC = ROOT / "docs" / "THEORETICAL_BOUNDS.md"


def _module() -> ModuleType:
    assert SCRIPT.is_file(), "scripts/render_theoretical_bounds.py is missing"
    spec = importlib.util.spec_from_file_location("render_theoretical_bounds", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _rows(text: str) -> dict[str, list[str]]:
    lines = [line for line in text.splitlines() if line.startswith("| ")]
    cells = [[cell.strip() for cell in line.strip("|").split("|")] for line in lines]
    return {row[0]: row for row in cells if row[0] != "game"}


def test_document_is_exactly_the_rendered_text() -> None:
    assert DOC.read_text(encoding="utf-8") == _module().render_markdown()


def test_document_rows_match_bounds_table() -> None:
    rows = _rows(DOC.read_text(encoding="utf-8"))
    table = bounds_table()
    assert list(rows) == [str(bound["game"]) for bound in table]
    for bound in table:
        expected = [
            str(bound["game"]),
            str(bound["family"]),
            str(bound["positions"]),
            str(bound["universe_size"]),
            f"{bound['outcome_space']:,}",
            f"1/{bound['outcome_space']:,}",
            *(
                f"{bound[key]:.4f}"
                for key in (
                    "mae_floor",
                    "mse_floor",
                    "within_tau_ceiling",
                    "median_within_tau",
                    "tau_mae",
                    "expected_hits",
                )
            ),
        ]
        assert rows[str(bound["game"])] == expected


def test_bingo5_uses_the_sections_bounds() -> None:
    row = _rows(DOC.read_text(encoding="utf-8"))["bingo5"]
    assert row[1] == "sections"
    assert row[6:11] == ["1.2000", "2.0000", "0.6000", "0.6000", "1.2000"]


def test_document_keeps_the_reading_guide() -> None:
    text = DOC.read_text(encoding="utf-8")
    assert text.startswith("# 理論限界（自動生成 / 手編集禁止）\n")
    assert "scripts/render_theoretical_bounds.py" in text
    for heading in ("## 読み方", "**MAE下限**", "**±1上限**", "標本不足"):
        assert heading in text


def test_check_mode_detects_drift(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    module = _module()
    target = tmp_path / "bounds.md"
    assert module.main(["--output", str(target)]) == 0
    assert target.read_text(encoding="utf-8") == module.render_markdown()
    assert module.main(["--output", str(target), "--check"]) == 0
    target.write_text(module.render_markdown().replace("0.6000", "0.2895"), encoding="utf-8")
    before = target.read_bytes()
    assert module.main(["--output", str(target), "--check"]) == 1
    assert target.read_bytes() == before
    capsys.readouterr()


def test_old_research_table_is_marked_as_the_old_format() -> None:
    text = (ROOT / "specs/001-full-coverage/research.md").read_text(encoding="utf-8")
    assert "| bingo5 | 3.8708 | 24.3889 | 0.2895 | 76,904,685 |" in text
    assert "旧形式の値" in text
