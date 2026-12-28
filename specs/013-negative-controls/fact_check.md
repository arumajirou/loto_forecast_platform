# 013 Negative controls — fact check

Checked on 2026-12-28 against `origin/main` = `3c87730`. Papers were read through page extraction, not in full;
no search for retractions or failed replications was completed (UNVERIFIED).

| # | Claim | Primary source | Verdict | Use in this project |
|---|---|---|---|---|
| 1 | A negative control exposes spurious effects; a null result does not prove absence of bias. | [Lipsitch et al. 2010](https://pmc.ncbi.nlm.nih.gov/articles/PMC3053408) | CONFIRMED (epidemiology; applied here by analogy) | `CLEAN` is not proof; no ACCEPT from this module |
| 2 | A Monte Carlo p-value must be (b+1)/(m+1); p = 0 breaks multiple-testing control. | [Phipson & Smyth, arXiv 1603.05766](https://arxiv.org/pdf/1603.05766) | CONFIRMED for permutation and Monte Carlo tests; the paper does not treat bootstrap in general | REQ-010; bootstrap error rate is measured by REQ-018 |
| 3 | Holm controls the family-wise error rate under any dependence. | [PMC2583789, Prop. 2, citing Holm 1979](https://pmc.ncbi.nlm.nih.gov/articles/PMC2583789) | CONFIRMED through a secondary citation; the 1979 paper was not read | shared rows across seeds and controls are allowed |
| 4 | A permutation test is exact only under exchangeability; with dependence it can be invalid. | [arXiv 2009.03170](https://arxiv.org/pdf/2009.03170) | CONFIRMED | shuffling is used to create a control series, not to test real data by permutation |
| 5 | Bingo5 has 8 squares and one of 5 numbers is chosen in each. | [Mizuho Bank](https://www.mizuhobank.co.jp/takarakuji/products/bingo5/index.html) | CONFIRMED (the page does not list the number range of each square; the ranges come from `GameGeometry`) | ±1 ceiling is 0.6000, see below |

## Contradictions found
- **Bingo5 ±1 ceiling.** `docs/THEORETICAL_BOUNDS.md` says 0.2895 (family `select`). The current code uses family `sections` and
  returns 0.6000; the median forecast also reaches 0.6000. The document is stale. This spec uses the code and does not edit the document.
- `evaluation/multiplicity.py::paired_bootstrap_p` can return 0 (observed in simulation). This spec does not use it.

## Simulations with the final windows (synthetic data only)
400 evaluation draws, Bingo5 200; 10% leak; 3 seeds; Holm over 36 tests; no-skill forecasts that differ from the baseline in every position.
`test_null_controls_rates.py`, 100 runs: flagged without skill 3%; leak found for both control kinds in at least one game 100%.

| Leak found for both kinds in | bingo5 | loto6 | loto7 | mini | numbers3 | numbers4 |
|---|---:|---:|---:|---:|---:|---:|
| test, 100 runs, 20 rows before the window | 44% | 100% | 95% | 84% | 64% | 81% |
| script, 400 runs, 20 rows before the window | 54% | 100% | 97% | 90% | 71% | 82% |
| script, 400 runs, 200 rows before the window (the default) | 48% | 100% | 98% | 93% | 78% | 91% |

The table that led to the owner decision (below, 400 draws in every game) showed 85% for numbers3. With Bingo5 at 200 draws it is 78%.

## Simulations after independent review, 200 draws (synthetic data only)
No-skill forecasts that differ from the baseline in every position; 10% leak; 200 draws, 3 seeds, Holm over 36 tests.
`test_null_controls_rates.py`, 100 runs, 2,000 resamples: flagged without skill 0%; leak found for both control kinds in at least one game 90%.
The reviewer's own implementation gave 2.4% and 92.5% over 4,000 runs. The 90% result sits exactly on the REQ-018 threshold.

Share of runs in which the leak was found for both control kinds in the named game (second part: separate script, 200 runs per row):

| Evaluation draws | bingo5 | loto6 | loto7 | mini | numbers3 | numbers4 |
|---:|---:|---:|---:|---:|---:|---:|
| 200 (test) | 20% | 47% | 11% | 8% | 11% | 11% |
| 200 (script) | 22% | 72% | 21% | 16% | 16% | 26% |
| 300 (script) | 62% | 100% | 84% | 72% | 52% | 72% |
| 400 (script) | 93% | 100% | 98% | 99% | 85% | 90% |
| 600 (script) | 100% | 100% | 100% | 100% | 97% | 100% |

The two 200-draw rows differ in the bootstrap (exact tail in the script, 2,000 resamples in the test), the history length and the constants
chosen for the forecasts. The size of each effect was not separated.

## Simulations before review (favourable case)
The forecast equalled the baseline in mini, loto6, loto7 and bingo5, which makes a leak easy to find and a false flag impossible in those games.
Six games × 6 tests, Holm alpha 0.05, 10,000 resamples, 120 runs per cell. Share of runs with at least one flag:

| Evaluation draws | No skill | 5% leak | 10% leak | 20% leak |
|---:|---:|---:|---:|---:|
| 50 | 3.3% | 13.3% | 69.2% | 100% |
| 200 | 2.5% | 100% | 100% | 100% |

- Baseline choice (mini, uniform data, 300 draws, 400 runs): the ±1-optimal constant beats the median forecast at p ≤ 0.05 in 95.5% of runs.
- Fixed number bias (numbers3 format, artificial bias, 1 run): a frequency model gained on both real order and shuffled order.

## Model facts listed in the request
Not used by this spec, which adds no model. Re-check on 2026-12-28:

| Model | Re-confirmed | Not confirmed today |
|---|---|---|
| [Chronos-3](https://huggingface.co/amazon/chronos-3-base) | base 473.4M, tiny 24.7M, Apache-2.0, PyPI 3.0.0 | commit SHA |
| [TimesFM-3.0](https://huggingface.co/google/timesfm-3.0-pytorch) | 330.7M, non-commercial license v1.0, PyPI 3.0.2 | commit SHA |
| [Timestral](https://huggingface.co/mistralai/Timestral-209M) | 209.3M, license tag `other`, absent from PyPI; GitHub HEAD `a534bdbd244d64f3d9d743f46c7bf6fc330ed4ff` | license text, HF commit SHA |
| [TabPFN-3.5](https://huggingface.co/Prior-Labs/tabpfn_3_5) | access request; model and outputs not for commercial or production use | commit SHA |

`huggingface.co` is blocked from the shell in this environment, so SHA, Python/torch and VRAM checks stay with specs 007–009.
