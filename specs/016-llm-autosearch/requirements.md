# 016 LLM autosearch: requirements

Issue: #485 (parent #479). Card: T-5051.
Status: PROPOSED. Requirements and design approved by the owner on 2026-12-28; no code exists yet. Progress: cards T-5052 to
T-5059 in `specs/020-local-llm-delivery/`, acceptance runs in `tasks.yaml`.

## Goal
With the same budget, find good forecast settings earlier than random search or Optuna TPE, and never claim an
improvement on data that has no signal.

## Scope
- In: a fixed evaluator, four proposers (Random, TPE, LLM, hybrid), a noise-aware gate, an append-only ledger, a
  resumable runner, a CLI, and verification on **synthetic data only**.
- Out: real draws, Holdout, Prospective, promotion, code edits by an LLM (designed in `design.md`, disabled), ticket
  strategy (`kpi_lab`). `specs/005` allows autonomous search on real data only after gate G2.

## Terms
- **Search / Validation / Confirmation**: three consecutive time segments of one series. Confirmation is the last 50
  draws (`holdout_size`). For real data it would be the Holdout, which this spec keeps closed.
- **Score**: Hit@±1 of one draw, averaged over all positions. The unit of every comparison is the draw.
- **Champion**: the setting kept by the gate. It is provisional and is not a claim of improvement.
- **Final decision**: the single test on Confirmation. Only this may say `IMPROVED`.

## Requirements

| ID | Requirement (EARS) | Tests |
|---|---|---|
| REQ-001 | THE evaluator SHALL take one validated setting and return the Hit@±1 of each draw; a proposer SHALL have no way to change its code, segments, metric, threshold or budget. | test_evaluator_returns_per_draw_scores, test_proposer_cannot_change_evaluator |
| REQ-002 | THE evaluator SHALL fit scalers, encoders, feature selection and estimators only on draws before the scored draw. WHEN a feature uses a value from the scored draw or later, THE leak check SHALL raise an error. | test_fit_uses_past_only, test_future_feature_is_detected |
| REQ-003 | THE search space SHALL be a versioned schema (feature groups, window, lags, estimator, regularisation, shrinkage to uniform, PMF smoothing, ensemble weights, decoder). WHEN a setting has an unknown key, a wrong type, a non-finite number or a value outside its range, THE validator SHALL reject it and SHALL NOT clamp it. | test_unknown_key_rejected, test_out_of_range_rejected_not_clamped |
| REQ-004 | Random, TPE, LLM and hybrid SHALL implement one interface, and trial 1 of every proposer SHALL be the same default setting. | test_same_interface, test_same_first_trial |
| REQ-005 | THE hybrid SHALL take every proposal from TPE and let the LLM revise a share fixed before the run (default 30 %, chosen by a seeded schedule). WHEN the LLM revises a proposal, THE setting that was evaluated SHALL be the one told to TPE. | test_hybrid_share_and_schedule, test_tpe_learns_evaluated_setting |
| REQ-006 | THE LLM prompt SHALL contain only the schema, past settings, their Search scores, the keep/reject bit, failure reasons and the remaining budget. Draw values, Validation numbers, Confirmation values and file paths SHALL NOT appear. | test_prompt_allowlist, test_changed_draws_with_same_scores_give_same_prompt |
| REQ-007 | THE LLM client SHALL connect only to a configured loopback address. WHEN the reply is not valid JSON, the connection breaks or the call times out, THE trial SHALL be recorded as failed, SHALL use one trial of the budget, and SHALL NOT be replaced by another proposer. | test_non_loopback_rejected, test_llm_failures_use_budget |
| REQ-008 | THE gate SHALL replace the champion only when, on Validation, the mean paired gain is larger than one paired standard error AND calibration is non-inferior AND the negative controls of `specs/013` show no such gain. A gain with zero variance SHALL be `DEGENERATE` and SHALL NOT replace the champion. | test_gate_one_standard_error, test_gate_calibration, test_gate_negative_control, test_gate_degenerate |
| REQ-009 | THE gate SHALL return only keep or reject to the proposer. LLM explanations and confidence SHALL NOT be an input of the gate. | test_gate_returns_one_bit, test_rationale_is_ignored |
| REQ-010 | THE number of trials SHALL be fixed before the run, and Confirmation SHALL be opened once, after the champion and its hash are frozen. A second opening SHALL raise an error. | test_trial_count_is_frozen, test_confirmation_opens_once |
| REQ-011 | THE final decision SHALL be `IMPROVED` only when the frozen champion passes every condition of `assess_promotion` against the ±1-optimal constant forecast (`position-modal`) at one-sided 5 %. A run whose champion is still the default setting SHALL end as `NO_CHANGE` without a test. | test_final_decision_table |
| REQ-012 | THE report SHALL always give the difference from `position-modal`, and SHALL split the gain into the part up to the fair-draw ceiling and the part above it. WHEN there is a part above the ceiling, THE report SHALL set `leak_review_required`. | test_gain_split_and_leak_review |
| REQ-013 | THE ledger SHALL be append-only and hold every trial, including failed, rejected and duplicate ones: parent, normalised setting, code SHA, data hash, seed, time, result and reason. WHEN a past line is changed or removed, verification SHALL fail. | test_all_trials_recorded, test_ledger_tamper_detected |
| REQ-014 | WHEN a normalised setting was already evaluated on the same data, code and seed, THE runner SHALL record a duplicate, use one trial and reuse the stored score. | test_duplicate_uses_budget_and_cached_score |
| REQ-015 | THE runner SHALL stop at 10 minutes per trial, 12 trials per cycle, 120 minutes per session, or 12 trials in a row without a keep. Proposal time, including LLM time, SHALL count. | test_limits, test_llm_time_counts |
| REQ-016 | WHEN a run is interrupted, a restart SHALL continue from the ledger and produce the same later trials as an uninterrupted run for Random and TPE. For LLM and hybrid, recorded replies SHALL be reused and never requested again. | test_resume_equals_uninterrupted, test_resume_reuses_llm_replies |
| REQ-017 | THE search process SHALL receive Search and Validation rows only, not the Confirmation path or rows. WHEN it tries to open the Confirmation file, THE attempt SHALL fail and be recorded. | test_search_process_has_no_confirmation, test_confirmation_read_attempt_blocked |
| REQ-018 | THE CLI SHALL default to `--data synthetic`. WHEN real data is requested, THE CLI SHALL refuse unless both an explicit flag and an owner approval record are present. | test_cli_defaults_to_synthetic, test_real_data_refused |
| REQ-019 | WHEN no LLM is available, LLM and hybrid results SHALL be `EXECUTION_PENDING`. A result made with a fake LLM SHALL be marked `MOCK` and SHALL be refused by the comparison report. | test_no_llm_is_pending, test_mock_refused_in_report |

## Verification on synthetic data (acceptance)

| ID | Criterion |
|---|---|
| ACC-01 No signal | Uniform draws, six games, each proposer judged separately. Stage 1 has 20 seeds a game (120 runs). FAIL when the lower one-sided 97.5 % Clopper-Pearson bound of the false `IMPROVED` rate is above 5 %; PASS when the upper bound is at most 10 %. Otherwise run stage 2, fixed at 200 seeds a game, with the same rule. There is no third stage. LLM and hybrid run stage 1 only. A result that is still open is `INCONCLUSIVE`. |
| ACC-02 Signal | Numbers4-shaped series: each digit repeats the previous one with probability p, otherwise it is uniform. Report the discovery rate with a 95 % interval for p = 0, 0.02, 0.05, 0.1, 0.2 beside the exact ceiling `0.3 + 0.7p`. Use a Confirmation of 50 draws (the real Holdout size) and, separately, of 400 draws. No threshold is set for the rate. |
| ACC-03 Leak | A future value mixed into a feature is detected for all six games. |
| ACC-04 Comparison | All four proposers, at least 20 paired seeds, at equal trials and at equal wall time. Report best Validation score by trial and by minute, and the Confirmation score. |
| ACC-05 Default | An LLM proposer becomes the default only when its mean paired Confirmation gain over TPE has a Holm-adjusted (LLM, hybrid) one-sided 95 % lower bound above 0 at **both** equal trials and equal time, and only when it passed ACC-01. Otherwise the default is TPE. |
| ACC-06 Stability | Report the spread, the mean and the worst seed. The best seed alone is never reported. |

## Limits
If draws are fair and independent, no search can stay above the theoretical Hit@±1 ceiling. The standard-error rule is
a filter against noise, not a significance test: see "Why the gate is not the claim" in `design.md`.
