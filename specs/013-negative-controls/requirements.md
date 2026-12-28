# 013 Negative controls — requirements

## Status
PROPOSED. Requirements and design approved by the owner on 2026-12-28; progress is in `tasks.yaml`.

## Context
Program: `specs/005-latest-research-integration` (FR-RES-04, §4; contract in `pm/detailed-design.md` §6).
Every new model is run on a time-shuffled series and on a uniform-random series with the same
procedure as on real data. A gain that also appears there is not evidence of predictability.
Fact check and simulations: `fact_check.md`.

Terms: *gain* = per-draw mean Hit@±1 of the model minus that of the constant
`theoretical_bounds(game, tau=1).tau_prediction`. *Development rows* = all rows except the last `holdout_size`.

## Already present (reused, not re-implemented)

| Existing code | Used for | Why it does not satisfy FR-RES-04 alone |
|---|---|---|
| `evaluation/sentinel.py` | leakage checks in `research_v3` | fits and scores the same rows; fixed tolerance, no p-value, no Holm |
| `kpi_lab/negative_controls.py` | ticket-pool coverage | scores ticket pools, not point forecasts of a model |
| `combinatorics/estimate.py::uniform_outcomes` | uniform draws, all game families | generator only |
| `evaluation/theory_general.py`, `accuracy_v2.py`, `multiplicity.py`, `metrics_general.py`, `power_analysis.py`, `splits.py` | baseline, draw scores, Holm, metrics, MDE, holdout split | building blocks |

These files SHALL NOT be modified by this spec.

## Requirements (EARS)

| ID | Requirement | Test |
|---|---|---|
| REQ-001 | THE `time_shuffled` function SHALL permute whole draws (all position columns together) with the given seed, keep `draw_no` and `draw_date` in their original order, and leave its input unchanged. | test_time_shuffled_permutes_whole_draws |
| REQ-002 | THE `uniform_random` function SHALL return legal draws of the given game with the same length, columns and `draw_no`/`draw_date` as the input, for all six games. | test_uniform_random_is_legal_for_every_game |
| REQ-003 | WHEN the same input and seed are given, THE generators SHALL return identical output; different seeds SHALL give different output. | test_generators_are_deterministic |
| REQ-004 | WHEN history has a missing or additional column (bonus and exogenous included), a non-finite or illegal value, or non-increasing `draw_no`, THE module SHALL raise ValueError. | test_invalid_history_rejected |
| REQ-005 | THE harness SHALL remove the last `holdout_size` rows (default 50) before generating controls or calling the model, and SHALL record `holdout_size` in the report. | test_holdout_rows_never_reach_model_or_controls |
| REQ-006 | THE harness SHALL call the same forecaster object with the same evaluation positions on real, shuffled and uniform series, giving for target row t only rows before t. | test_same_procedure_and_only_past_rows |
| REQ-007 | WHEN the point forecast or PMF for the first target changes after later histories are withheld from the batch, THE harness SHALL raise ValueError naming both possible causes: a leak, or a forecaster that is not deterministic. Forecasters SHALL fix their random seed per target. | test_batch_leak_detected, test_random_forecaster_error_names_both_causes |
| REQ-008 | WHEN a forecast has a wrong shape or a non-finite value, THE harness SHALL raise ValueError and SHALL NOT substitute another forecast. | test_invalid_forecast_is_an_error |
| REQ-009 | THE comparison baseline SHALL be the ±1-optimal constant forecast; the median forecast SHALL be reported but never used for a decision. | test_baseline_is_tau_optimal_constant |
| REQ-010 | THE p-value SHALL be one-sided, resample draws (never positions), and equal (k+1)/(B+1), so it is never 0. WHEN B is too small to reach alpha after Holm, THE module SHALL raise ValueError. | test_p_value_is_draw_level_and_never_zero, test_too_few_resamples_rejected |
| REQ-011 | THE harness SHALL run every control with 3 seeds and 400 evaluation draws by default (Bingo5: 200); WHEN fewer rows are available, THE harness SHALL raise ValueError and SHALL NOT shorten the window. | test_default_seeds_and_window, test_insufficient_rows_rejected |
| REQ-012 | THE control tests of one model (games × 2 controls × seeds) SHALL form one Holm family, separate from the program family of real-data tests. | test_control_family_is_per_model |
| REQ-013 | THE harness SHALL replace 10% of the control forecasts by the true draw and repeat the test; THE result SHALL be recorded per game and control kind. WHEN the known leak is not detected for a control kind in a game, THE control status of that game SHALL be `INCONCLUSIVE`, unless a control is significant in any game (`TRIPPED` for all games). A detection in another game SHALL NOT count. | test_known_leak_is_detected, test_undetected_leak_is_inconclusive, test_known_leak_is_judged_per_game |
| REQ-014 | WHEN any control gain is significant after Holm, THE decision SHALL be `REJECTED` with reason `UNIFORM_GAIN` or `SHUFFLE_GAIN`. | test_control_gain_rejects |
| REQ-015 | WHEN no control is significant and the real-data gain is not significant after Holm over the supplied program family (models × games × metrics), THE decision SHALL be `REJECTED` with reason `NO_REAL_GAIN`. | test_no_real_gain_rejects |
| REQ-016 | WHEN the real gain is significant and the control status of that game is `CLEAN`, THE decision SHALL be `ELIGIBLE_FOR_JUDGE`; WHEN it is `INCONCLUSIVE`, `INCONCLUSIVE`. THE module SHALL never return ACCEPT or VERIFIED. | test_decision_table |
| REQ-017 | THE report SHALL contain per series: Hit@±1, MAE, MSE, RMSE, set-overlap hits where the game supports them, the median-forecast Hit@±1, gain, raw and adjusted p-value, minimum detectable effect, seeds, and SHA-256 of input and forecasts (PMF included when supplied); calibration and log loss SHALL be computed when a PMF is supplied and otherwise be `NOT_PROVIDED`. | test_report_fields |
| REQ-018 | On six games of uniform data, a forecaster with no skill, whose forecast differs from the baseline in every position, SHALL be flagged in at most 5% of runs beyond simulation error, and a 10% leak SHALL be flagged for both control kinds in at least one game in at least 90% of runs. The detection rate of each game SHALL be printed; it has no threshold. | test_simulated_error_rates, test_no_skill_forecast_differs_from_baseline |

## Differences from the program contract
- MODIFIED: "keeps columns" is limited to `draw_no`, `draw_date` and position columns. Exogenous columns are rejected in v1,
  because it is undecided whether they should move with the draw or stay with the date.
- ADDED: known-leak check (REQ-013), separate Holm family (REQ-012), `holdout_size` cut (REQ-005), batch-leak check (REQ-007).
- CHANGED on 2026-12-28 after independent review: REQ-013 and REQ-016 judge the known leak per game (owner decision). REQ-007, REQ-017 and REQ-018
  were made more precise; the 5% and 90% thresholds are unchanged. REQ-011: 200 → 400 evaluation draws except Bingo5 (owner decision).
- UNCHANGED: both REJECTED conditions of §6.

## Non-functional
- No new dependency, no `uv.lock` change, no GPU, no network. New module added to `.github/mypy-scope.txt`.
- Tests use synthetic data only. Holdout and Prospective data are not opened.

## Out of scope
Exogenous variables, running real models or real data, a CLI, changes to `kpi_lab` or `sentinel`, PMF decoding (spec 011).

## Acceptance
- All REQ tests, `tests/test_sentinel.py`, `tests/test_kpi_lab_minimal.py`, Ruff, mypy and `scripts/sdd/check_spec_trace.py specs/013-negative-controls` exit 0.
- Independent review by an actor other than the implementer. Until then the status is EXECUTED, not VERIFIED.
