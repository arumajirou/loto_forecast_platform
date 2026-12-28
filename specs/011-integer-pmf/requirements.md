# 011 Integer PMF and ±1-optimal point forecast — requirements

## Status
PROPOSED. Waiting for owner approval of this file and `design.md`. No code has been written.

## Context
Program: `specs/005-latest-research-integration` (FR-RES-01; contract in `pm/detailed-design.md` §4).
Foundation models return quantiles, and their point forecast is the 0.5 quantile. The primary metric is Hit@±1,
and the median is not the number that maximises it. This spec adds one shared path:
quantiles or class probabilities → integer PMF → the numbers that maximise the expected Hit@±1.
Fact check and simulations: `fact_check.md`.

**What this can and cannot do.** It removes a loss caused by reading a forecast the wrong way. On fair, independent draws it
cannot sustain more than the constant forecast of `theoretical_bounds`, which is the comparison baseline.

## Already present (reused, not re-implemented)

| Existing code | Used for | What is missing |
|---|---|---|
| `probabilistic/decoder.py` (`WITHIN_TAU`) | legal ±1-optimal decoding of a PMF | takes a PMF only; no path from quantiles; digit ties go to the smallest number |
| `probabilistic/pmf.py::validate_mass` | PMF validation | — |
| `evaluation/theory_general.py` | exact fair-draw PMF, baseline, reference for tests | — |
| `evaluation/null_controls.py` | negative controls; already accepts points and a PMF | — |
| `chronos2_campaign/calibration_methods.py::rearrange_quantiles` | explicit repair of crossing quantiles by the caller | — |

These files SHALL NOT be modified by this spec.

## Requirements (EARS)

| ID | Requirement | Test |
|---|---|---|
| REQ-001 | THE `quantiles_to_pmf` function SHALL convert quantiles (P, Q) into a PMF (P, K) over consecutive integers, with every value >= 0 and every row summing to 1 (atol 1e-9). | test_pmf_rows_are_valid (Hypothesis) |
| REQ-002 | THE probability of integer k SHALL be F(k+0.5) − F(k−0.5), where F interpolates linearly between the given quantiles. | test_pmf_matches_hand_calculation |
| REQ-003 | THE probability below the lowest and above the highest level SHALL be spread evenly up to the edge of the support. | test_tail_mass_reaches_support_edges |
| REQ-004 | WHEN neighbouring quantiles are equal, THE function SHALL place their probability on that number. | test_equal_quantiles_become_point_mass |
| REQ-005 | WHEN quantiles are non-finite, decrease, or have a wrong shape, or levels are not strictly increasing inside (0, 1), THE function SHALL raise `InvalidProbability` and SHALL NOT repair the input. | test_invalid_quantiles_rejected |
| REQ-006 | WHEN some quantiles of a row lie outside the support, THE function SHALL clip them to its edge; WHEN all of them do, it SHALL raise `InvalidProbability`. | test_clip_and_reject_out_of_support |
| REQ-007 | THE `probs_to_pmf` function SHALL map class probabilities (P, C) to the support, give classes outside the support 0, and renormalise; WHEN no probability is left in a row, it SHALL raise `InvalidProbability`. | test_probs_to_pmf |
| REQ-008 | THE `hit_pm1_point` function SHALL return, per position, the integer k in the support that maximises p[k−1]+p[k]+p[k+1]; ties (atol 1e-9) SHALL go to the smallest expected absolute error, then to the smaller k. | test_point_is_window_maximum (Hypothesis), test_tie_rule |
| REQ-009 | THE `decode_hit_pm1` function SHALL return a legal outcome for all six games. WHEN the per-position optimum is not strictly ascending in a select game, it SHALL return the best legal combination from the existing decoder. | test_decoded_outcome_is_legal (Hypothesis), test_illegal_optimum_uses_decoder |
| REQ-010 | THE `game_pmf_from_quantiles` function SHALL use, per position, only numbers that can occur there (mini n1: 1–27; Bingo5: the 5 numbers of the section), and SHALL return shape (P, universe_size). | test_position_support_per_game |
| REQ-011 | WHEN the exact fair-draw quantiles are given on the 13-level and on the 9-level (0.1–0.9) grid, THE decoded forecast SHALL reach `within_tau_ceiling` within 0.001 for all six games. | test_exact_quantiles_reach_ceiling |
| REQ-012 | WHEN quantiles are estimated from 200 simulated fair draws, THE mean expected Hit@±1 SHALL be at least 0.03 above that of the rounded median in mini, loto6 and loto7, and not more than 0.001 below it in the other games. | test_gain_over_rounded_median |
| REQ-013 | THE points and PMF SHALL be accepted unchanged by `null_controls.run_controls`, and an unskilled quantile forecaster on synthetic data SHALL NOT be reported as `ELIGIBLE_FOR_JUDGE`. | test_works_with_negative_controls |
| REQ-014 | THE same input SHALL always give the same output; the input arrays SHALL stay unchanged. | test_pure_and_deterministic |

## Differences from the program contract (§4) — need approval
- MODIFIED, ties: §4 sends ties to the smaller k. On a flat digit distribution that is 1 instead of 4: the same Hit@±1 (0.3),
  but MAE 3.7 instead of 2.5. REQ-008 uses the tie rule of `theoretical_bounds`.
- ADDED, legality (REQ-009): §4 is per position only. With noisy quantiles 1–26% of simulated select-game forecasts were illegal.
  The legal version lost nothing in expected Hit@±1.
- ADDED: support per position (REQ-010); an error when a whole row is outside the support (REQ-006).
- UNCHANGED: the three function names and their array shapes.

## Non-functional
- No new dependency, no `uv.lock` change, no GPU, no network. New module added to `.github/mypy-scope.txt`.
- Synthetic data only. Holdout and Prospective data are not opened.

## Out of scope
- Real models and real data. The existing providers keep returning the median; their contract does not change.
- Provider adapters for games other than the 7-position contract of Chronos-3.
- Smoothing the PMF (see `design.md`), calibration, CRPS, a CLI, and changes to scoring code.

## Acceptance
- All REQ tests, `tests/test_hit_at_1_decoder.py`, `tests/probabilistic/test_strict_pmf_contract.py`, `tests/evaluation/test_null_controls.py`,
  `tests/harness`, Ruff, mypy and `scripts/sdd/check_spec_trace.py specs/011-integer-pmf` exit 0.
- Independent review by an actor other than the implementer. Until then the status is EXECUTED, not VERIFIED.
