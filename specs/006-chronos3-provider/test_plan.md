# 006 Chronos-3 provider — test plan

| Level | File | Needs | Covers |
|---|---|---|---|
| Unit (provider) | tests/models/providers/test_chronos3_provider.py | none (runner faked by monkeypatching subprocess.run and paths) | REQ-001..008 |
| Unit (runner) | tests/scripts/test_run_chronos_3_provider.py | none (fake pipeline_factory) | REQ-009..011 |
| Regression | existing Chronos tests (tests/test_chronos_2_runtime_audit.py, tests/chronos2_campaign, tests/adapters/chronos2) | as today | REQ-012 |
| Runtime smoke | scripts run on RTX 5070 Ti via GPU supervisor (T-0607) | GPU, cached weights | NFR-02, AGENTS runtime certification |

Fixtures: 520 synthetic MiniLoto-like draws (integers 1..31, seed 7) with draw_date; one copy with a NaN; one copy without n7.
Negative controls and evaluation are not part of this spec (spec 013 / evaluation campaign).
