# 008 Timestral provider — requirements

## Status
PROPOSED

## Context
Program: `specs/005-latest-research-integration` (FR-TS-03). Issue 487, cards T-5072 and T-5073.
The structure mirrors `specs/006-chronos3-provider`: a provider class that starts a runner script
inside `environments/timestral-py313`.

## Confirmed facts (operator, 2026-12-28)

| Item | Value |
|---|---|
| Install source | `git+https://github.com/mistralai/timestral` (not on PyPI), version 1.0.0 |
| Source commit | `a534bdbd244d64f3d9d743f46c7bf6fc330ed4ff` |
| Weights | `mistralai/Timestral-209M` |
| Revision | `9874d252ab0aae16f7f7c999f98f98d6ad7d8365` |
| `model.safetensors` SHA-256 | `1456effb9927e3daa8c7234f10497e3424233869245a9c72b8ecebaf7ad2b7fa` |
| `config.json` SHA-256 | `1764139bb6d37ee5ff543f470495c086cfa6c373f7134fc61c7e3d844538bfd8` |
| Quantile levels in `config.json` | 21: 0.01, 0.05 to 0.95 in steps of 0.05, 0.99 |
| Environment | `environments/timestral-py313/uv.lock`, 51 entries, locked, not installed |
| Licence | code Apache-2.0; weights Modified MIT with a revenue clause (20M USD per month); the owner confirmed on 2026-12-28 that it does not apply |

The API below was read in the source at the pinned commit. No inference has been run yet.

## Requirements (EARS)

| ID | Requirement | Card |
|---|---|---|
| REQ-001 | THE provider registry SHALL map model id `timestral-209m` to `TimestralProvider`. | T-5073 |
| REQ-002 | THE runner SHALL pass a context of shape `(P, T)`: P independent series. Shape `(1, P, T)` makes the positions variates of one series and SHALL NOT be used. | T-5072 |
| REQ-003 | THE provider SHALL take the positions from the game geometry, for all six games, and send them in the request. THE runner SHALL use those positions and SHALL NOT import `loto`, which is not installed in the isolated environment. | T-5072, T-5073 |
| REQ-004 | THE runner SHALL call `forecast` with `prediction_length=1`, `symmetric_averaging=True` and `clip_nonnegative=True`, all explicit, and without covariates. | T-5072 |
| REQ-005 | THE runner SHALL check that `Forecast.quantiles` has shape `(P, 1, 1, 21)` and return `(P, 21)`. Any other shape SHALL be `INVALID_OUTPUT`. | T-5072 |
| REQ-006 | WHEN `Forecast.quantile_levels` differs from the 21 levels above, THE runner SHALL return `INVALID_OUTPUT`. | T-5072 |
| REQ-007 | WHEN the weight or config file is missing or its SHA-256 differs, THE runner SHALL return `MODEL_WEIGHTS_MISSING` without loading the model. | T-5072 |
| REQ-008 | THE runner SHALL load with `TimestralForecaster.from_pretrained(snapshot_dir, device=..., local_files_only=True)`. It SHALL NOT use the network or another model. | T-5072 |
| REQ-009 | WHEN the request names another model, repository, revision or source commit, THE runner SHALL return a non-OK status and exit 0. | T-5072 |
| REQ-010 | WHEN a quantile is missing, not finite or decreasing along the levels, THE provider SHALL raise `FoundationProviderError`. It SHALL NOT sort or repair the values. | T-5073 |
| REQ-011 | THE provider SHALL return a `QuantileForecast` whose revision is the pinned one and whose settings hold every option of REQ-004 and the source commit. | T-5073 |

## Fixed values
Seed 42, horizon 1, context: the last 2048 draws (or all, when fewer).

## Non-functional
- Peak VRAM at most 14 GB (program NFR-02), measured on the real GPU after T-5073.
- Unit tests use a fake forecaster: no GPU, no network, no weights, no `timestral` import.
- No weights and no raw predictions of this model in the public repository.
