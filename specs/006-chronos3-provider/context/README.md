# Context packs

Context packs are generated per task just before execution (after T-0601 fixes the tests), using
`specs/005-latest-research-integration/templates/context-pack.md`. They are not committed when they
would duplicate source files; instead each card lists the exact files and line ranges to include:

| Task | Include |
|---|---|
| T-0603 | scripts/run_chronos_2_provider.py (all), tests/scripts/test_run_chronos_3_provider.py (all), design.md "Runner interface" |
| T-0604 | src/loto/models/providers/base.py (all), chronos.py lines 1-30, 323-443, 599-647, tests/models/providers/test_chronos3_provider.py (all), scripts/run_chronos_3_provider.py constants |
| T-0605 | src/loto/models/providers/registry.py (all), the registry test |
