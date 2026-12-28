# 013 Negative controls — design

## Status
PROPOSED. Approved by the owner on 2026-12-28.

## Files
```
src/loto/evaluation/null_controls.py          NEW  generators, comparison, harness, decision
tests/evaluation/test_null_controls.py        NEW  REQ-001..017
tests/evaluation/test_null_controls_rates.py  NEW  REQ-018 simulation
.github/mypy-scope.txt                        MODIFIED  one line
```
The name avoids confusion with `kpi_lab/negative_controls.py` (ticket pools).
If the module exceeds about 400 lines, generators move to `null_series.py`; task cards stay ≤ 200 changed lines.

## Interface
```python
Forecaster = Callable[[Sequence[pd.DataFrame]], np.ndarray]   # N histories -> (N, P) finite floats
ControlKind = Literal["time_shuffled", "uniform_random"]
ControlStatus = Literal["CLEAN", "TRIPPED", "INCONCLUSIVE"]
Outcome = Literal["REJECTED", "INCONCLUSIVE", "ELIGIBLE_FOR_JUDGE"]

def time_shuffled(history: pd.DataFrame, seed: int) -> pd.DataFrame
def uniform_random(history: pd.DataFrame, game: str, seed: int) -> pd.DataFrame

@dataclass(frozen=True)
class ControlConfig:
    holdout_size: int = 50
    eval_draws: int = 200
    min_train: int = 200
    seeds: tuple[int, ...] = (1, 2, 3)
    alpha: float = 0.05
    n_boot: int = 10_000
    known_leak_fraction: float = 0.10

def evaluate_series(history: pd.DataFrame, game: str, forecaster: Forecaster, config: ControlConfig, ...) -> SeriesResult
def run_controls(histories: Mapping[str, pd.DataFrame], forecaster_for: Callable[[str], Forecaster],
                 model_id: str, config: ControlConfig = ControlConfig()) -> ControlReport
def decide(report: ControlReport, real_family_p: Mapping[tuple[str, str, str], float], alpha: float = 0.05) -> dict[str, Decision]
```
`real_family_p` keys are (model, game, metric) and must hold every test of the research cycle. `decide` returns one decision per game.
A batch interface is used because the current providers start one process per call: one model needs
200 × 6 × (1 real + 2 controls × 3 seeds) = 8,400 forecasts. Existing `predict(history)` providers fit through a loop adapter.

## Flow
1. Validate, then cut the last `holdout_size` rows. Shuffling after the cut keeps holdout values out of the controls.
2. Build 1 real + 2 × 3 control series per game.
3. For the last `eval_draws` rows, pass `rows[:t]` for each target t; re-run the first target alone and compare (atol 1e-3).
4. Per draw: model score − constant score, from `draw_clustered_hit_at_1_scores`.
5. One-sided bootstrap over draws, p = (k+1)/(B+1). `paired_bootstrap_p` is not used because it can return 0.
6. Repeat step 4–5 with 10% of the forecasts replaced by the truth (known leak).
7. Holm per model over all control tests; Holm over the program family for real data; decide.

## Decision table (first match wins)

| Control significant | Real gain significant | Known leak detected | Outcome | Reason |
|---|---|---|---|---|
| uniform | any | any | REJECTED | UNIFORM_GAIN: pipeline defect or leak |
| shuffled only | any | any | REJECTED | SHUFFLE_GAIN: leak, or a fixed bias of the numbers; not time dependence |
| none | no | any | REJECTED | NO_REAL_GAIN |
| none | yes | no | INCONCLUSIVE | KNOWN_LEAK_MISSED |
| none | yes | yes | ELIGIBLE_FOR_JUDGE | — |

A control in any game rejects the model in every game, because the pipeline is shared.

## Decisions and alternatives
- **200 control draws, not 50.** In simulation (6 games, 6 tests each), a 5% leak was flagged in 13% of runs with 50 draws
  and 100% with 200; a no-skill forecaster was flagged in 3.3% and 2.5% of runs.
- **Separate Holm family for controls.** Merging them with the program family would make leaks harder to detect as more models are added.
- **±1-optimal baseline.** On random mini data a constant ±1-optimal forecast "beats" the median forecast in 96% of 300-draw runs.
- **SHUFFLE_GAIN stays REJECTED** as in §6. A fixed number bias survives shuffling, so the reason code keeps it visible for a separate study.

## Known limits
- CLEAN does not prove the absence of a leak; it covers only leaks that also act on these series.
- A leak in feature or data preparation before `history` is built is not visible to this harness.
- The bootstrap p-value is approximate; REQ-018 measures its error rate.
- For select games the real history is assumed to be sorted ascending, as `GameGeometry` requires.

## Tasks after approval
T-1301 failing tests and hashes → T-1302 generators and validation → T-1303 comparison and harness →
T-1304 decision and report → T-1305 simulation, regression, review.
`test_plan.md`, `tasks.yaml` and `trace.csv` are written in T-1301, after the requirement IDs are approved.
