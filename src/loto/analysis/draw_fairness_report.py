"""T-5122 (issue 492): fairness report wording and no number recommendation."""

from __future__ import annotations


def build_fairness_report(p_values: dict[str, float]) -> dict[str, object]:
    """Return the fairness report for Monte Carlo p-values (test name -> p)."""
    significant: list[str] = []
    lines: list[str] = []
    for name in sorted(p_values):
        p = p_values[name]
        if p < 0.05:
            significant.append(name)
            lines.append(f"{name}: 有意 (p={p:.3f})、別期間での確認待ち")
        else:
            lines.append(f"{name}: この大きさ以上の偏りは見つからなかった")
    return {
        "wording": "\n".join(lines),
        "significant": significant,
        "recommendation": None,
    }
