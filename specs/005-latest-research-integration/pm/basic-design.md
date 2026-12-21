# Program 005 — basic design (基本設計書)

Status: PROPOSED. Platform-wide design: `docs/unified-platform/BASIC_DESIGN.md` (LOTO-BD-041).
This document covers only what program 005 adds.

## 1. Component view

```
 history (6 games, canonical)          exogenous-feature-platform (FeatureSpec, ForecastInput, PIT hash)
        │                                         │
        ▼                                         ▼
 ┌────────────────────────┐            ┌──────────────────────────┐
 │ TS providers (main env)│            │ Tabular providers        │
 │ Chronos3Provider   006 │            │ TabPFN35Provider     009 │
 │ TimesFM3Provider   007 │            │ KumoTabularProvider  010 │
 │ TimestralProvider  008 │            └────────────┬─────────────┘
 └───────────┬────────────┘                         │
             │ subprocess + JSON (schema_version 1) │ class probs / regression
             ▼                                      │
 ┌────────────────────────┐                         │
 │ isolated runner        │  environments/<name>-py313, weights in ~/.cache/huggingface
 │ scripts/run_<m>.py     │                         │
 └───────────┬────────────┘                         │
             │ quantiles (7 × Q)                    │
             ▼                                      ▼
 ┌──────────────────────────────────────────────────────────┐
 │ PMF layer 011: quantiles / probs → integer PMF → point   │
 └───────────┬──────────────────────────────────────────────┘
             ▼
 ┌────────────────────┐   ┌──────────────────────┐   ┌─────────────────────────┐
 │ RAF gate 012       │──▶│ evaluation (existing)│──▶│ negative controls 013   │
 │ (on/off per fold)  │   │ rolling CV, Holm     │   │ shuffled + uniform      │
 └────────────────────┘   └──────────┬───────────┘   └────────────┬────────────┘
                                     ▼                            ▼
                          independent Judge ──▶ evidence ledger (public sanitized / private full)
```

## 2. Design principles
- New model = new provider class + new isolated runner + new environment. Existing providers are
  never modified (Q11). Pattern reference: Chronos-2 (`src/loto/models/providers/chronos.py`,
  `scripts/run_chronos_2_provider.py`).
- The main environment never imports torch or a model library for new providers; it talks to the
  runner over JSON files. This keeps the main lock file stable and lets each model pin its own torch.
- All probabilistic outputs pass through one PMF layer (011) before scoring, so every model is
  scored by the same rule.
- Retrieval (012) is opt-in per fold and is disabled automatically when it does not beat the
  non-retrieval forecast on inner validation.
- Every evaluated model also runs on both negative controls; a gain that appears there is rejected.

## 3. External interfaces

| Interface | Direction | Format | Owner spec |
|---|---|---|---|
| Provider ↔ runner | main env → isolated env | request/response JSON, schema_version 1 (detailed-design §3) | 006–008 |
| Hugging Face cache | runner reads | `~/.cache/huggingface/hub/models--<org>--<name>/snapshots/<sha>` | 004 pins |
| Feature platform | tabular providers read | `ForecastInput` with point-in-time hash | 009, 010 |
| GPU supervisor | wraps runner | `docs/GPU_EXCLUSIVE_SUPERVISOR.md` + LLM unload step (NFR-07) | 005 P0 |
| Evidence ledger | all steps append | JSONL (ledger-schema.md) | 005 |
| Local LLM | reads task card, edits allowed paths | Markdown task card + context pack | templates |

## 4. Environments

| Env dir | Model(s) | Python | Notes |
|---|---|---|---|
| `environments/chronos3-py313` | Chronos-3 | 3.13 | `chronos-forecasting>=3.0` (T-0602) |
| `environments/timesfm3-py313` | TimesFM-3.0 | 3.13 | `timesfm` 3.0.x; non-commercial license |
| `environments/timestral-py313` | Timestral-209M | 3.13 | not on PyPI; install source must be resolved first (FR-TS-03) |
| `environments/tabpfn35-py313` | TabPFN-3.5 | 3.13 | research-only license |
| `environments/kumo-py313` | Kumo-Tabular | 3.13 | `structured-data-models` 0.4.x |

## 5. GPU and LLM coexistence
Sequence for every GPU run: unload LLM server model → verify free VRAM ≥ 15 GB → supervisor runs
the runner → record peak VRAM → release → reload LLM only if the loop continues. The unload step is
new work in P0 (requirements NFR-07).
