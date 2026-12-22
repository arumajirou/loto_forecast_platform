# 015 Mutation testing — design

```
.github/mutation-scope.txt     NEW (T-1501)  "<module path> <test path> [<test path>...]" per line
scripts/sdd/run_mutation.py    NEW (T-1501)  reads the scope, runs mutmut per module in a temporary copy,
                                             prints one JSON line per module, exit 0 even when mutants survive
```
The runner is Python instead of the shell script first planned, so unit tests can cover it without mutmut.

mutmut 3.10.0 reads `setup.cfg` when `pyproject.toml` has no `[tool.mutmut]` table, so the runner writes
`setup.cfg` into the temporary copy only. Keys: `source_paths`, `only_mutate`,
`pytest_add_cli_args_test_selection`, `max_stack_depth=8`. `mutmut export-cicd-stats` writes
`mutants/mutmut-cicd-stats.json` with killed, survived, total, no_tests, skipped, suspicious, timeout, segfault.

score = (killed + timeout) / (total - skipped). Mutants without tests count against the score.

Ledger line: kind `evaluation`, task_id of the module's implementation task, metrics as in REQ-003.

## Tasks
Status lives in `tasks.yaml`. T-1500 RED tests → T-1501 runner → T-1502 first real run → T-1503 report table.
