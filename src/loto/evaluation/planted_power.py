"""T-5202: detection-rate report with Wilson interval per model, rule, strength."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence

Z = 1.96  # two-sided 95% normal quantile, fixed by the card


def detection_report(
    outcomes: Mapping[tuple[str, str, int], Sequence[bool]],
) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    for key in sorted(outcomes):
        model, rule, strength = key
        hits = outcomes[key]
        n = len(hits)
        k = sum(1 for hit in hits if hit)
        p = k / n
        denom = 1.0 + Z * Z / n
        center = (p + Z * Z / (2 * n)) / denom
        half = Z * math.sqrt((p * (1 - p)) / n + Z * Z / (4 * n * n)) / denom
        rows.append(
            {
                "model": model,
                "rule": rule,
                "strength": strength,
                "rate": float(p),
                "wilson_low": float(center - half),
                "wilson_high": float(center + half),
            }
        )
    return rows


def power_verdict(hits: int) -> str:
    if hits == 0:
        return "NO_DEMONSTRATED_POWER"
    return "HAS_POWER"
