# DDD: domain model

This file fixes the words and the boundaries. A card may use only these words, and it changes one context.

## Bounded contexts

| Context (`context` in the model) | Responsibility | Main modules | Issues |
|---|---|---|---|
| evaluation | Scores, controls, comparison and promotion | `src/loto/evaluation/`, `src/loto/orchestration/research_v3.py` | 480, 489, 490, 492, 500 |
| probability | Distributions, decoding, pooling | `src/loto/probabilistic/`, `src/loto/ensemble/` | 483, 494, 495, 501 |
| forecasting | Model runners and providers | `scripts/run_*_provider.py`, `src/loto/models/` | 481, 486, 487, 502 |
| data | Fetch, canonical draws, storage | `src/loto/data/`, `src/loto/features/` | 496, 497, 503 |
| sealing | Proof that a forecast existed before the draw | `src/loto/sealing/` | 499 |
| ticket-search | Search and comparison of ticket sets | `src/loto/kpi_lab/`, `src/loto/combinatorics/`, `src/loto/strategy/`, `src/loto/autosearch/` | 484, 485, 491, 498 |
| monitoring | Drift and promotion gates of campaigns | `src/loto/sktime_campaign/`, `src/loto/autogluon_campaign/` | 505 |
| runtime | GPU handover, environments, weights | `src/loto/gpu_exclusive/`, `environments/` | 482, 493, 504 |

Dependency direction: data -> forecasting -> probability -> evaluation -> monitoring. An arrow means "is used by".
`evaluation` never imports a model runner. Runners exchange JSON files with the main environment.

## Glossary

| Word | Meaning | Do not confuse with |
|---|---|---|
| draw | One official result of one game | row (one position of one draw) |
| position | Index of a number after ascending sort; for Numbers, the digit place | the number itself |
| raw forecast | Model output, may be fractional | integer forecast |
| integer forecast | `floor(raw + 0.5)`, rule `half_up_v1` | clipped or legal ticket |
| Hit@±1 | Share of positions where abs(integer forecast - actual) <= 1 | exact hit |
| ceiling | Best expected Hit@±1 of any forecaster on fair draws | target score |
| best constant | The fixed numbers that reach the ceiling | random baseline |
| ticket | A legal set of numbers for one draw | forecast per position |
| select / score / sealed | Segments to choose, to measure, to report once | train / validation |
| leak | Information from after the forecast time | good performance |
| protocol | All settings that must be equal for a comparison | configuration |

## Value objects and invariants

| Value object | Invariant | Owner |
|---|---|---|
| IntegerForecast | Whole, finite numbers; not clipped | T-5001 |
| HitMatrix | Boolean, same shape as its input, no broadcasting | T-5001 |
| ProtocolIdentity | Different rounding or loss gives a different hash | T-5004, T-5101 |
| QuantileForecast | Levels ascending, no crossing, 40-hex revision, fractional values kept | T-5031 |
| PositionPmf | Non-negative, sums to 1, zero outside the game range | T-5032, T-5151 |
| AuditVerdict | PASS, FAIL or NOT_CHECKED; only PASS allows promotion | T-5094 |
| DrawHistory | One game, ascending draw numbers without gaps, append-only versions | T-5171, T-5232 |
| ForecastSeal | Contains game, draw, planned draw time and lock time | T-5191 |

## Rules for changing the model

1. A new word is added here before a card uses it.
2. A card that needs two contexts is split at the value object between them.
3. Old evidence keeps its old meaning. New rules get a new version name and never rewrite stored results.
