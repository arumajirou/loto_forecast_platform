# 011 Integer PMF and ±1-optimal point forecast — test plan

| Level | File | Needs | Covers |
|---|---|---|---|
| Unit and property (Hypothesis) | tests/probabilistic/test_integer_pmf.py | none | REQ-001..010, REQ-014 |
| Simulation | same file | CPU only; exact fair-draw quantiles on 2 grids × 6 games; 50 runs × 6 games of 200 synthetic draws | REQ-011, REQ-012 |
| Integration | same file | `null_controls.run_controls` on synthetic mini, numbers3 and bingo5 | REQ-013 |
| Regression | tests/test_hit_at_1_decoder.py, tests/probabilistic/test_strict_pmf_contract.py, tests/evaluation/test_null_controls.py, tests/harness, tests/sdd | as today | existing behaviour unchanged |

Hit rates in the simulations are exact expected values under the fair-draw law, not counts, so no significance test is needed.
No real draws, model weights, GPU, network, Holdout or Prospective data are used.
