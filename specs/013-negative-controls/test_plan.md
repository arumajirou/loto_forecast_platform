# 013 Negative controls — test plan

| Level | File | Needs | Covers |
|---|---|---|---|
| Unit | tests/evaluation/test_null_controls.py | none (synthetic draws, constant and leaky fake forecasters) | REQ-001..017 |
| Simulation | tests/evaluation/test_null_controls_rates.py | CPU only; 100 runs × 6 games × 2 controls × 3 seeds × 400 draws (Bingo5 200) | REQ-018 |
| Regression | tests/test_sentinel.py, tests/test_kpi_lab_minimal.py, tests/evaluation, tests/sdd | as today | existing behaviour unchanged |

REQ-018 limit: 100 runs cannot show that the error rate is below 5%; the test fails only when the observed rate exceeds
5% by more than 2.33 binomial standard errors (10.1%, i.e. 11 or more of 100 runs). Detection is asserted per run (any game); rates per game are printed.
No real draws, model weights, GPU, network, Holdout or Prospective data are used.
