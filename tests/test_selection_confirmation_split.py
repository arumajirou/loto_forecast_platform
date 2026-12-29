"""T-5103 (issue #490): freeze the candidate on the first half; PACE sees only the second."""

from __future__ import annotations

import numpy as np
import pytest

from loto.evaluation.selection import CandidateMetrics, select_by_primary_metric
from loto.orchestration import research_v3

ALPHA: float = 0.05
N_CANDIDATES: int = 20
N_SEEDS: int = 200
N_CONFIRM: int = 200
CHUNK: int = 10
PROMOTION_LIMIT: int = 20


def _random_candidates(rng: np.random.Generator) -> list[CandidateMetrics]:
    rows: list[CandidateMetrics] = []
    for index in range(N_CANDIDATES):
        hit = float(rng.uniform(0.2, 0.5))
        rows.append(
            CandidateMetrics(
                model_id=f"c{index:02d}",
                metrics={
                    "hit_at_1": hit,
                    "all_positions_hit_at_1": hit,
                    "mae": float(rng.uniform(3.0, 6.0)),
                    "rmse": float(rng.uniform(4.0, 8.0)),
                },
            )
        )
    return rows


def test_selection_draw_passed_to_pace_is_an_error() -> None:
    candidate_hits = np.zeros(3)
    champion_hits = np.zeros(3)
    with pytest.raises(ValueError, match="selection"):
        research_v3.confirm_frozen_candidate(
            "c00", (0, 1, 2), (2, 3, 4), candidate_hits, champion_hits, alpha=ALPHA
        )
    state = research_v3.confirm_frozen_candidate(
        "c00", (10, 11, 12), (0, 1, 2), candidate_hits, champion_hits, alpha=ALPHA
    )
    assert "decision" in state


def test_random_candidates_do_not_clearly_exceed_five_percent_promotion() -> None:
    promotions = 0
    selection_ids = tuple(range(N_CONFIRM, N_CONFIRM + N_CANDIDATES))
    confirmation_ids = tuple(range(N_CONFIRM))
    for seed in range(N_SEEDS):
        rng = np.random.default_rng(seed)
        frozen = select_by_primary_metric(_random_candidates(rng))
        candidate_hits = (rng.random(N_CONFIRM) < 0.3).astype(float)
        champion_hits = (rng.random(N_CONFIRM) < 0.3).astype(float)
        state = research_v3.confirm_frozen_candidate(
            frozen.model_id,
            selection_ids,
            confirmation_ids,
            candidate_hits,
            champion_hits,
            alpha=ALPHA,
            chunk_size=CHUNK,
        )
        if state["decision"] == "ACCEPT":
            promotions += 1
    # Ville: under the null a valid gate accepts with prob <= alpha, so the count is
    # dominated by Binomial(200, 0.05) (mean 10, sd ~3.1). 20 is ~3 sd above the mean,
    # so a correct gate passes reliably; a gate clearly above 5% (>=15%) exceeds it.
    assert promotions <= PROMOTION_LIMIT
