"""Render docs/THEORETICAL_BOUNDS.md from loto.evaluation.theory_general.bounds_table()."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from loto.evaluation.theory_general import bounds_table

ROOT = Path(__file__).resolve().parents[1]
DOC = ROOT / "docs" / "THEORETICAL_BOUNDS.md"

HEADER = (
    "| game | family | slots | universe | 全事象数 | 1口当選確率 | MAE下限 | MSE下限 |"
    " ±1上限 | 中央値予測の±1 | ±1最適のMAE | E[hits] |"
)
ALIGN = "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|"


def render_markdown() -> str:
    lines = [
        "# 理論限界（自動生成 / 手編集禁止）",
        "",
        "`scripts/render_theoretical_bounds.py` で再生成できます。"
        "値は `fractions.Fraction` による厳密計算です。",
        "",
        HEADER,
        ALIGN,
    ]
    for bound in bounds_table():
        lines.append(
            f"| {bound['game']} | {bound['family']} | {bound['positions']} |"
            f" {bound['universe_size']} | {bound['outcome_space']:,} |"
            f" 1/{bound['outcome_space']:,} | {bound['mae_floor']:.4f} |"
            f" {bound['mse_floor']:.4f} | {bound['within_tau_ceiling']:.4f} |"
            f" {bound['median_within_tau']:.4f} | {bound['tau_mae']:.4f} |"
            f" {bound['expected_hits']:.4f} |"
        )
    lines.extend(
        [
            "",
            "## 読み方",
            "",
            "- **MAE下限** は各スロットの厳密中央値を定数予測したときの値。"
            "どのモデルもこれを母集団平均で下回れません。",
            "- **±1上限** は窓確率を最大化する予測の値。MAE下限とは**同時達成不可能**です"
            "（`tau_mae > mae_floor` かつ `median_within_tau < within_tau_ceiling`"
            " をテストで強制）。",
            "- 標本の観測値が下限を下回った場合、それは改善ではなく**標本不足**の証左です。",
            "",
        ]
    )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=str, default=str(DOC))
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args(argv)
    text = render_markdown()
    path = args.output
    if args.check:
        try:
            current = open(path, encoding="utf-8").read()
        except OSError:
            print(f"missing: {path}", file=sys.stderr)
            return 1
        if current != text:
            print(f"drift: {path}", file=sys.stderr)
            return 1
        return 0
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
