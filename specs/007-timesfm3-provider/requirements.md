# 007 TimesFM-3.0 provider — requirements

## Status
PROPOSED

## Context
Program: `specs/005-latest-research-integration` (FR-TS-02). Issue 486, cards T-5062 and T-5063.
The existing TimesFM 2.x provider and its environment SHALL NOT be modified.
The structure mirrors `specs/006-chronos3-provider`: a provider class that starts a runner script
inside `environments/timesfm3-py313`.

## Confirmed facts (operator, 2026-12-28)

| Item | Value |
|---|---|
| Package | `timesfm[torch]==3.0.2`, import name `timesfm3` |
| Wheel SHA-256 | `cfa3d22ddc3f019f0d9d95f19055428c4a4713526dafd7e5d1a7769782e7613f` |
| Weights | `google/timesfm-3.0-pytorch` |
| Revision | `297aa8f81ab7e152fa70c00de64e2da596d50572` |
| `model.safetensors` SHA-256 | `a7592b0a8432baee54483254e5647856911ce69e09d09a9bb65904b2d98f17da` |
| `config.json` SHA-256 | `ff17bbc07b792c5a904cca265b8468579d736a4fe84981da25eb871b0a125bc6` |
| Quantile levels in `config.json` | 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9 |
| Environment | `environments/timesfm3-py313/uv.lock`, 51 entries, locked, not installed |
| Weight licence | research only; the owner approved it for personal research on 2026-12-28 |

The API below was read in the source of the pinned wheel. No inference has been run yet.

## Requirements (EARS)

| ID | Requirement | Card |
|---|---|---|
| REQ-001 | THE provider registry SHALL map model id `timesfm-3.0` to `TimesFM3Provider`; `timesfm` and `timesfm-2.5` SHALL keep their present class. | T-5063 |
| REQ-002 | THE runner SHALL pass each position as its own one-dimensional float32 context, `contexts=[c_1, ..., c_P]`. A two-dimensional context makes the positions variates of one series and SHALL NOT be used. | T-5062 |
| REQ-003 | THE provider SHALL take the positions from the game geometry, for all six games, and send them in the request. THE runner SHALL use those positions and SHALL NOT import `loto`, which is not installed in the isolated environment. | T-5062, T-5063 |
| REQ-004 | THE runner SHALL call `predict_batch` with every option explicit: `horizon=1`, `return_quantiles=True`, `use_symmetric_averaging=False`, `make_positive=False`, `sort_quantiles=True`, `use_znorm=False`, `padding_mode="none"`. | T-5062 |
| REQ-005 | THE runner SHALL read `quantiles[0]` of each `ForecastOutput` (shape `(1, 9)`) and return an array of shape `(P, 9)` in input order. | T-5062 |
| REQ-006 | WHEN the levels reported by the loaded model differ from the nine levels above, THE runner SHALL return `INVALID_OUTPUT`. | T-5062 |
| REQ-007 | WHEN the weight or config file is missing or its SHA-256 differs, THE runner SHALL return `MODEL_WEIGHTS_MISSING` without loading the model. | T-5062 |
| REQ-008 | THE runner SHALL pass the local snapshot directory and `local_files_only=True`. It SHALL NOT use the network or another model. | T-5062 |
| REQ-009 | WHEN the request names another model, repository or revision, THE runner SHALL return a non-OK status and exit 0. | T-5062 |
| REQ-010 | WHEN a quantile is missing, not finite or decreasing along the levels, THE provider SHALL raise `FoundationProviderError`. | T-5063 |
| REQ-011 | THE provider SHALL return a `QuantileForecast` whose revision is the pinned one and whose settings hold every option of REQ-004. | T-5063 |
| REQ-012 | THE provider SHALL mark the tails below 0.1 and above 0.9 as unknown. They SHALL NOT be extrapolated silently. | T-5063 |
| REQ-013 | THE provider SHALL label the model `research-only`. | T-5063 |

## Fixed values
Seed 42, horizon 1, batch size P, context: the last 2048 draws (or all, when fewer).

## Non-functional
- Peak VRAM at most 14 GB (program NFR-02), measured on the real GPU after T-5063.
- Unit tests use a fake forecaster: no GPU, no network, no weights, no `timesfm3` import.
- No weights and no raw predictions of this model in the public repository.
