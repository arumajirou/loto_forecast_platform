# 016 LLM autosearch: design

## Status
PROPOSED. Approved by the owner on 2026-12-28. No code exists yet. Details fixed while splitting the cards are listed
under "Details fixed in the cards".

## Overview
```
proposer --setting--> validate --> evaluator(Search) --per-draw scores--> evaluator(Validation) --> gate --keep/reject--> proposer
                         |                 |                                                          |
                         +-----------------+------------------ ledger (append-only) ------------------+
after the last trial: freeze champion hash --> judge process opens Confirmation once --> report
```
The gate runs only for a trial whose mean Search score beats the champion's; the others are rejected without touching
Validation. The proposer sees the same `reject` in both cases.

## Files
```
src/loto/autosearch/space.py       NEW  schema, validation, normalisation, hash
src/loto/autosearch/forecast.py    NEW  one setting -> forecast from earlier rows only
src/loto/autosearch/evaluator.py   NEW  rolling-origin per-draw scores, leak check
src/loto/autosearch/proposers.py   NEW  Random, TPE
src/loto/autosearch/llm_proposers.py NEW  LLM, hybrid
src/loto/autosearch/llm_client.py  NEW  loopback-only JSON client, timeout
src/loto/autosearch/gate.py        NEW  keep/reject
src/loto/autosearch/isolation.py   NEW  search in a child process without Confirmation
src/loto/autosearch/judge.py       NEW  opens Confirmation once, after the search process has ended
src/loto/autosearch/runner.py      NEW  budgets, resume, ledger events
src/loto/autosearch/report.py      NEW  final decision, gain split, comparison
src/loto/autosearch/synthetic.py   NEW  no-signal and signal series
src/loto/autosearch/cli.py         NEW  `python -m loto.autosearch.cli`
tests/autosearch/                  NEW  one test file per module, plus the rate simulation
```

## Reuse
| Need | Existing code | Note |
|---|---|---|
| Ledger with a hash chain | `kpi_lab.ledger.ExperimentLedger` | used as it is |
| Schema check | `kpi_lab.proposer.ParameterSpec` | **not reused**: it clamps out-of-range values, REQ-003 rejects them |
| Negative controls | `evaluation.null_controls.run_controls` | run only for a champion candidate; too slow for each trial |
| Baseline | `position-modal` | the ±1-optimal constant |
| Ceiling | `evaluation.theory_general.theoretical_bounds` | fair-draw ceiling |
| Final conditions | `evaluation.promotion.assess_promotion` | all conditions |
| Multiple comparisons | `evaluation.multiplicity.holm` | ACC-05 |

## Interface
```python
Decision = Literal["KEEP", "REJECT"]
Outcome = Literal["IMPROVED", "NO_CHANGE", "NOT_IMPROVED", "INCONCLUSIVE", "EXECUTION_PENDING", "MOCK"]

@dataclass(frozen=True)
class Trial:                       # everything a proposer may know about the past
    setting: Mapping[str, Scalar]
    search_score: float | None     # None when the trial failed
    decision: Decision
    failure: str | None

class Proposer(Protocol):
    def propose(self, history: Sequence[Trial], remaining: int) -> Mapping[str, Scalar]: ...

def evaluate(setting: Setting, series: pd.DataFrame, game: str, segment: range) -> Scores        # hit and Brier per draw, ECE
def gate(candidate: Scores, champion: Scores, controls: Callable[[], ControlReport]) -> tuple[Decision, str]    # the reason goes only to the ledger
def judge(ledger, frozen_champion_hash: str, confirmation: Path, ...) -> JudgeResult | None      # raises on a second call; None for the default
```

## Search space v1
`feature_groups` (subset of calendar, gap, frequency, lag), `window` 20 to 1000, `lags` 1 to 20, `estimator` (modal,
frequency, ridge, logistic), `regularisation` 1e-4 to 1e2 (log), `shrink_to_uniform` 0 to 1, `pmf_smoothing` 0 to 5,
`ensemble_weight` 0 to 1, `decoder` (mode, ±1-optimal). The default first trial is `modal` with the ±1-optimal decoder,
which equals the baseline. A change to the space needs a new version and a new run.

## Why the gate is not the claim
On data without signal a one-standard-error gate keeps something by chance far more often than 5 %. A quick simulation
(4,000 runs; numbers4-shaped uniform draws; 11 skill-free candidates; 200 Validation draws) gave:

| Step | Runs with a false result |
|---|---|
| Gate keeps at least one candidate | 57 % |
| Then also significant on 50 Confirmation draws, one-sided 5 % | 2.6 % |

So the champion is only a working choice, and only the single test on Confirmation can say `IMPROVED`. ACC-01 therefore
counts false `IMPROVED` results; the false-keep rate is reported beside it without a limit.

## What 50 Confirmation draws can show
Best possible case: a forecast that already knows the rule of ACC-02, tested against `position-modal` at one-sided 5 %
(4,000 runs). The search itself can only do worse.

| p | Ceiling | 50 draws | 200 draws | 400 draws |
|---|---|---|---|---|
| 0 | 0.300 | 5 % | 5 % | 5 % |
| 0.02 | 0.314 | 9 % | 15 % | 21 % |
| 0.05 | 0.335 | 17 % | 44 % | 69 % |
| 0.1 | 0.370 | 40 % | 89 % | 99 % |
| 0.2 | 0.440 | 87 % | 100 % | 100 % |

With 50 draws a small signal is usually missed, so `NOT_IMPROVED` does not prove that there is no signal. ACC-02 uses
both sizes to separate "the search did not find it" from "the test could not see it".

Both simulations are simplified and are not acceptance evidence; ACC-01 and ACC-02 must be run with the real code.

## Isolation of Confirmation
The runner starts the search as a child process with a temporary directory that holds only Search and Validation rows.
The Confirmation file is written by the parent, outside that directory, and its path is not passed in arguments,
environment or configuration. File opens in the child go through an audit hook with an allowlist, and an attempt is
recorded and fails. This protects against mistakes and against anything an LLM can put in a setting. It is not a
sandbox against hostile code; LLM code editing stays disabled for that reason.

## LLM
- Endpoint and model name come from configuration; the client accepts loopback hosts only and never follows redirects.
- The reply is JSON checked by `space.py`. Prompt, reply, model name and reply time go to the ledger.
- The local LLM shares one GPU slot with coding batches, so a comparison run must have the server to itself. Otherwise
  the equal-time comparison (ACC-04) is not valid.

## LLM code editing (design only, disabled)
It would need its own spec: a container without network, a read-only evaluator, a patch limited to one file, human review
of every patch, and new negative controls. Nothing in this spec enables it.

## Research used
Read as preprints. None of them tests lottery data.

| Source | Taken from it |
|---|---|
| [2610.28798](https://arxiv.org/abs/2610.28798) | replace the champion only above one paired standard error (heuristic) |
| [2612.15967](https://arxiv.org/abs/2612.15967) | fix the number of evaluations in advance |
| [2606.11045](https://arxiv.org/abs/2606.11045) | return only keep or reject from Validation |
| [2611.06607](https://arxiv.org/abs/2611.06607) | fixed candidate count, Holdout opened once |
| [2603.17381](https://arxiv.org/abs/2603.17381) | several independent searches |
| [2612.07372](https://arxiv.org/abs/2612.07372) | module structure only |
| [2603.24647](https://arxiv.org/abs/2603.24647) | TPE as the main proposer, LLM revises 30 % (80 % was worse) |
| [2606.21641](https://arxiv.org/abs/2606.21641) | same first settings for every method (abstract only) |

## Risks
| Risk | Handling |
|---|---|
| 12 trials are too few for TPE to leave its random start-up phase | record `n_startup_trials`; use 4 instead of the Optuna default of 10; compare at 12 and 48 trials |
| ACC-01 needs up to 1,200 runs | statistical models only, CPU, at most 8 processes; Random and TPE for all runs, LLM and hybrid for stage 1 only |
| The ECE margin rejects useful but too cautious forecasts: the uniform default has an ECE of 0 | trial with throwaway code (12 random searches per p, not acceptance evidence): of the settings with enough gain, 38 of 40 passed at p = 0.1, 42 of 57 at 0.2 and 26 of 73 at 0.5; all passed the Brier margin. The rule stays as approved; report the reject reasons in ACC-02 |
| The LLM adds nothing | expected as possible; ACC-05 keeps TPE as the default |

## Implementation order
| Card | Content | Requirements |
|---|---|---|
| T-5052 | space, synthetic series | REQ-003 |
| T-5053 | forecast from one setting | REQ-002 |
| T-5054 | evaluator, leak check, gate | REQ-001, 002, 008, 009 |
| T-5055 | runner, budgets, ledger events, resume | REQ-010, 013 to 016 |
| T-5056 | Random and TPE | REQ-004, 005, 016 |
| T-5057 | LLM client, LLM and hybrid | REQ-004 to 007, 016 |
| T-5058 | search process without Confirmation, judge | REQ-010, 017 |
| T-5059 | final decision, comparison report, CLI | REQ-011, 012, 018, 019 |

T-5057 and T-5058 do not depend on each other. After T-5059 the operator runs ACC-01 to ACC-05 (`tasks.yaml`). Every card
changes at most 200 lines. `trace.csv` maps each requirement to its tests and card.

## Details fixed in the cards
- The forecasts are deterministic, so `evaluate` has no seed; the seed belongs to the series and the proposer.
- Random and TPE keep no state. Each proposal is derived from the seed and the history, so a resumed run equals a run
  without a stop.
- Estimators are fitted again every 50 draws, always on earlier rows only.
- The gate asks for the slow negative controls only when gain and calibration have passed.
- Calibration margins are those of `assess_promotion`: Brier at most 1.02 times, ECE at most 0.02 above.
- The negative controls take their seeds from run seed and data hash. With fixed seeds every run would meet the same uniform
  control series, and a setting that fails there by chance would fail in every run.
- The search process gets the proposer as `module:function` plus JSON arguments, so it does not need to know the LLM proposers.
- Real data has no loader in this spec: even with flag and approval record the CLI stops until gate G2.

## Owner decisions
1. `IMPROVED` is decided only by one test on Confirmation; the one-standard-error rule only guides the search.
2. False `IMPROVED` rate on no-signal data: 120 runs first, 1,200 if undecided, limits as in ACC-01.
3. TPE stays the default unless an LLM proposer is better at equal trials and at equal time.
4. Real data stays refused in the CLI until gate G2 and a separate owner approval.
