# 011 Integer PMF and ±1-optimal point forecast — fact check

Checked on 2026-12-28 against `origin/main` = `d866fb7`. Papers were read through page extraction, partly from stored copies, not in full.
No search for retractions or failed replications was completed (UNVERIFIED). None of these sources uses lottery data.

| # | Claim | Primary source | Verdict | Use in this project |
|---|---|---|---|---|
| 1 | The best point forecast for the loss 1(\|x−y\| > c) is the midpoint of the modal interval of length 2c, not the median. | [Gneiting, arXiv 0912.0902, §3.5](https://arxiv.org/pdf/0912.0902) | CONFIRMED | REQ-008 with c = 1 on integers |
| 2 | The modal interval is elicitable, so Hit@±1 is a consistent score for it. | [Brehmer & Gneiting, arXiv 2007.05709](https://arxiv.org/abs/2007.05709) (abstract) | CONFIRMED for elicitability; the second half is our reading | Hit@±1 may rank forecasts made for it |
| 3 | A finite quantile grid does not determine the distribution; tails need assumptions that are not in the forecast. | [arXiv 2510.19345, §4.4](https://arxiv.org/pdf/2510.19345) | CONFIRMED | tail rule is stated in REQ-003 and listed as a limit |
| 4 | Quantiles are marginal and do not give a joint distribution. | same, §2.2 (about time steps; applied here to positions by analogy) | CONFIRMED | known limit |
| 5 | Sorting crossing quantiles never moves them further from the true curve. | [Chernozhukov et al., arXiv 0704.3649, Prop. 4](https://arxiv.org/pdf/0704.3649) | CONFIRMED | allowed as an explicit step by the caller, never silent |
| 6 | Classical sample quantiles behave differently for discrete data. | [Ma, Genton & Parzen 2011](https://www.ism.ac.jp/editsec/aism/63/0227.pdf) (abstract) | CONFIRMED | known limit about quantiles that jump |
| 7 | An existing R package treats repeated quantiles as point masses, uses a monotone spline inside and a normal tail outside. | [distfromq 1.0.4](https://ftp.fau.de/cran/web/packages/distfromq/refman/distfromq.html) | CONFIRMED | REQ-004 follows it; spline and normal tail are not used |
| 8 | Chronos-3 covers levels 0.001 to 0.999. | [model card](https://huggingface.co/amazon/chronos-3-base) | CONFIRMED (stored copy of 2026-12-21) | the 13-level grid of spec 006 lies inside this range |

## Findings in the repository
- **Fractional forecasts lose a third of the hits.** `draw_clustered_hit_at_1_scores` counts \|forecast − actual\| <= 1. A fractional median such as
  15.4 can only hit 2 numbers (15, 16); an integer hits 3. `Chronos3Provider.predict` returns the fractional median. In the simulation
  below this alone lowers mini from 0.242 to 0.160.
- The contract in program 005 §4 has no rule for illegal combinations and uses a tie rule that differs from `theoretical_bounds`.

## Simulation 1: exact quantiles of the fair-draw law
Expected Hit@±1, both grids (13 levels of spec 006; 9 levels 0.1–0.9). "Smooth" = probability spread over k ± 0.5.

| Game | Median, whole number | Ceiling | This design, smooth quantiles | This design, jumping quantiles |
|---|---:|---:|---:|---:|
| mini | 0.2474 | 0.2941 | 0.2941 | 0.2786 |
| loto6 | 0.1899 | 0.2350 | 0.2350 | 0.2290 |
| loto7 | 0.2429 | 0.2923 | 0.2923 | 0.2818–0.2821 |
| numbers3 / numbers4 | 0.3000 | 0.3000 | 0.3000 | 0.3000 |
| bingo5 | 0.6000 | 0.6000 | 0.6000 | 0.6000 |

## Simulation 2: imperfect quantiles
400 runs per row, 13 levels. "200 draws": quantiles estimated from 200 simulated fair draws. "Noise": exact quantiles plus normal noise with
standard deviation 1. The largest standard error is 0.0009. "Illegal" is the share of runs in which the per-position optimum is not ascending.

| Game | Input | Fractional median | Rounded median | This design | With smoothing | Illegal before REQ-009 |
|---|---|---:|---:|---:|---:|---:|
| mini | 200 draws | 0.1603 | 0.2423 | 0.2876 | 0.2901 | 1.0% |
| mini | noise | 0.1603 | 0.2401 | 0.2708 | 0.2786 | 7.8% |
| loto6 | 200 draws | 0.1275 | 0.1915 | 0.2281 | 0.2304 | 3.8% |
| loto6 | noise | 0.1270 | 0.1906 | 0.2152 | 0.2215 | 12.5% |
| loto7 | 200 draws | 0.1663 | 0.2482 | 0.2858 | 0.2875 | 7.2% |
| loto7 | noise | 0.1648 | 0.2472 | 0.2711 | 0.2771 | 26.2% |
| numbers3 | both | 0.2000 | 0.3000 | 0.3000 | 0.3000 | 0% |
| bingo5 | both | 0.4000 | 0.5994–0.6000 | 0.6000 | 0.6000 | 0% |

- In every row the design stays at or below the ceiling. The constant ±1-optimal forecast reaches the ceiling without any model.
- One artificially frequent number (10% of the probability moved, 1,000 draws): design 0.3308 / 0.2802 / 0.3286 for mini / loto6 / loto7,
  0.3700 for numbers3 and 0.6400 for bingo5; the rounded median 0.2154 / 0.1723 / 0.2411 / 0.2703 / 0.6400. When a model does carry a signal, reading the
  median can lose it. With smoothing: 0.3316 / 0.2796 / 0.3274 / 0.3700 / 0.6399.
- The simulated draws got uniform noise of ±0.5 before the quantiles were taken, which is the shape linear interpolation assumes. The reviewer
  repeated it without noise: gain over the rounded median +0.042 / +0.037 / +0.035 for mini / loto6 / loto7 with 200 draws, and
  +0.033 / +0.027 / +0.026 with 50 draws. Quantiles outside the possible numbers did not occur here; see the known limits in `design.md`.
- numbers4 was run only in Simulation 1 and in an earlier version of Simulation 2 (0.3000 everywhere).

Scripts and logs: `evidence/` in the project files of this spec (not in the repository).
