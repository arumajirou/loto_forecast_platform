# 006 Chronos-3 provider — requirements

## Status
PROPOSED

## Context
Program: `specs/005-latest-research-integration` (FR-TS-01). Model: `amazon/chronos-3-base`
(473M, Apache-2.0, `chronos-forecasting>=3.0`, class `Chronos3Pipeline`). This spec is also the
G0 pilot: tasks T-0603..T-0605 are implemented by the local LLM.
The existing `ChronosProvider` (Chronos-Bolt, T5, Chronos-2) SHALL NOT be modified.

## Requirements (EARS)

| ID | Requirement | Test |
|---|---|---|
| REQ-001 | THE provider registry SHALL map model id `chronos-3-base` to `Chronos3Provider`. | test_registry_maps_chronos3 |
| REQ-002 | WHEN the configured revision is not a full 40-hex commit SHA, THE Chronos3Provider SHALL raise FoundationProviderError with status `INVALID_REQUEST`. | test_rejects_non_sha_revision |
| REQ-003 | WHEN history lacks any of columns n1..n7 or draw_date, THE Chronos3Provider SHALL raise FoundationProviderError with status `INVALID_REQUEST` before starting the runner. | test_missing_columns_rejected |
| REQ-004 | WHEN history contains NaN in n1..n7, THE Chronos3Provider SHALL raise FoundationProviderError with status `INVALID_REQUEST` before starting the runner. | test_nan_history_rejected |
| REQ-005 | WHEN the runner returns status OK, THE Chronos3Provider.predict SHALL return a float ndarray of shape (7,) with finite values equal to the 0.5 quantile per position. | test_predict_returns_median_shape_7 |
| REQ-006 | WHEN the runner returns status OK, THE Chronos3Provider SHALL expose `last_quantiles` of shape (7, len(QUANTILE_LEVELS)), non-decreasing along the level axis, and `last_quantile_levels`. | test_quantiles_monotonic |
| REQ-007 | WHEN the runner returns a non-OK status, THE Chronos3Provider SHALL raise FoundationProviderError carrying that status and message. | test_runner_error_propagates |
| REQ-008 | WHEN the runner produces no response file, THE Chronos3Provider SHALL raise FoundationProviderError with status `PROVIDER_EXECUTION_FAILED` including the return code. | test_missing_response_fails |
| REQ-009 | THE runner SHALL reject requests whose model_id, repo_id or revision differ from its constants, or whose local_files_only is not true, by writing a response with a non-OK status and exiting 0. | test_runner_rejects_unsupported_request |
| REQ-010 | THE runner SHALL call Chronos3Pipeline.predict_quantiles with prediction_length 1 and the fixed QUANTILE_LEVELS on the last 2048 draws, SHALL reject a request whose seed, prediction_length, context_length or batch_size differ from the fixed values with `INVALID_REQUEST`, and SHALL accept a pipeline factory argument so tests run without weights or GPU. | test_runner_uses_fixed_parameters, test_runner_rejects_non_fixed_parameters |
| REQ-011 | THE runner response SHALL include device, peak_vram_bytes (0 on CPU), weight_sha256 and config_sha256; WHEN snapshot files are missing or differ from pinned hashes, THE runner SHALL return `MODEL_WEIGHTS_MISSING` without loading the pipeline. | test_runner_response_fields, test_runner_rejects_missing_snapshot_files, test_runner_rejects_pinned_hash_mismatch |
| REQ-012 | Existing Chronos tests SHALL still pass unchanged. | existing suite |

## Non-functional
- Peak VRAM ≤ 14 GB on RTX 5070 Ti (program NFR-02), measured in T-0607.
- Revision and file hashes come from a reviewed network resolution (T-0606), never invented.
- Unit tests need no GPU, no network and no weights.

## Acceptance
- All REQ tests pass in the main environment: `uv run pytest -q tests/models/providers/test_chronos3_provider.py tests/scripts/test_run_chronos_3_provider.py`.
- Runtime certification smoke (T-0607) on GPU recorded in the ledger.
- Independent review (T-0608) VERIFIED.
