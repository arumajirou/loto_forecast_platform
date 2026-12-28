# 011 Integer PMF and ±1-optimal point forecast — design

## Status
PROPOSED. Approved by the owner on 2026-12-28; progress is in `tasks.yaml`.

## Files
```
src/loto/probabilistic/integer_pmf.py         NEW  conversion and decoding (about 150 lines)
tests/probabilistic/test_integer_pmf.py       NEW  REQ-001..014
.github/mypy-scope.txt                        MODIFIED  one line
```

## Interface
```python
def quantiles_to_pmf(quantiles: np.ndarray, levels: Sequence[float], support: np.ndarray) -> np.ndarray  # (P,Q) -> (P,K)
def probs_to_pmf(probs: np.ndarray, classes: np.ndarray, support: np.ndarray) -> np.ndarray              # (P,C) -> (P,K)
def hit_pm1_point(pmf: np.ndarray, support: np.ndarray) -> np.ndarray                                    # (P,K) -> (P,) int

def game_pmf_from_quantiles(quantiles: np.ndarray, levels: Sequence[float], game: str) -> np.ndarray     # -> (P, universe_size)
def decode_hit_pm1(pmf: np.ndarray, game: str) -> list[int]                                              # legal outcome
```
Errors: `InvalidProbability` (a `ValueError`) from `probabilistic/pmf.py`. Nothing is replaced silently.
`support` must be consecutive increasing integers.

## Flow
1. Validate shape, finiteness, order and levels. Crossing quantiles are an error; a caller that wants a repair calls
   `rearrange_quantiles` first, so the repair is visible.
2. Clip quantiles to [first − 0.5, last + 0.5] of the support; reject a row that lies completely outside.
3. Build F: linear between (quantile, level) points, plus (first − 0.5, 0) and (last + 0.5, 1). Equal quantiles are a jump.
4. PMF[k] = F(k + 0.5) − F(k − 0.5).
5. Score each k by p[k−1] + p[k] + p[k+1]; apply the tie rule.
6. If the result is legal, return it: it is also the best legal one. Otherwise use
   `decode_select_distribution(..., objective=WITHIN_TAU)`.

A caller of the negative controls builds `Forecast(points, pmf)` from steps 4 and 6. `integer_pmf` does not import `loto.evaluation`.

## Decisions and alternatives
Numbers are from simulations on fair draws (`fact_check.md`), not from real draws.

- **Linear interpolation.** Exact quantiles on 13 or 9 levels already reach the ceiling in all games. A spline (as in `distfromq`)
  adds assumptions without a measurable gain here.
- **Tails up to the support edge.** Extending the outermost slope instead was equal on 13 levels and up to 0.005 worse on 9 levels.
  Parametric tails are not needed, because the support is finite.
- **No smoothing in this version.** A fixed 5-number smoothing kernel raised the simulated Hit@±1 by up to 0.009, but the simulated truth is
  itself smooth, which favours smoothing. With one artificially frequent number it helped in one game and hurt slightly in three.
  Its strength should be chosen on training data in the automatic search (spec 016), not fixed here without evidence.
- **Legal outcome for select games.** The primary metric does not need it, but a forecast that cannot be drawn is not usable and
  `GameGeometry` rejects it. It cost nothing in the simulations.
- **Providers unchanged.** `predict()` keeps returning the 0.5 quantile, because spec 006 tests and certifies that contract.

## Known limits
- The PMF is only as good as the model's quantiles. This layer adds no information about the next draw.
- If a model returns quantiles that jump between whole numbers (the textbook quantile of a discrete law), linear interpolation shifts the
  probability down by up to half a number. Mini then reached 0.2786 instead of 0.2941, still above the median (0.2474).
  The output form of each real model must be checked when it is first evaluated.
- Quantiles outside the possible numbers are clipped (REQ-006), so all probability out there is counted for the edge number. A wide forecast can
  then move the chosen number from the centre to the edge. In the reviewer's exact calculation with normal-shaped forecasts that were right,
  mini reached 0.234, against 0.269 for the rounded median and for dropping the outside probability; on fair draws clipping was better
  (0.287 against 0.225). Before a real model is connected, the share of quantiles outside the range must be measured, and the owner
  decides whether REQ-006 stays.
- When the fallback decoder is used, ties go to the smaller numbers, not to the smallest expected error as in REQ-008, and positions that did
  not collide can move. The expected Hit@±1 is not lower.
- With 9 levels the shape of the outer 10% on each side is unknown. Log loss there reflects the even spread, not the model.
- Positions are treated separately; the PMF is not a joint distribution of a draw.
- Improvement over a median must be reported as "reading" gain, never as predictability. Only a gain over the ±1-optimal constant counts.

## Tasks after approval
T-1101 failing tests, hashes, test plan and trace → T-1102 conversion (REQ-001..007) → T-1103 point and legal decoding (REQ-008..010) →
T-1104 simulation, negative controls, regression, lint and types → T-1105 independent review.
