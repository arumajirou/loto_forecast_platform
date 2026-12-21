# 015 Mutation testing — design

```
.github/mutation-scope.txt     NEW (T-1501)  "<module path> <test path> [<test path>...]" per line
scripts/sdd/run_mutation.sh    NEW (T-1501)  reads scope, runs mutmut per module in a temp mutants_dir,
                                             prints killed/survived/timeout/score, exit 0 even when mutants survive
```
mutmut 3.x config keys used (pyproject `[tool.mutmut]` equivalents passed per run): `source_paths`,
`pytest_add_cli_args_test_selection`, `mutants_dir`, `max_stack_depth=8`.
Ledger line: kind `evaluation`, task_id of the module's implementation task, metrics as in REQ-003.

## Tasks
| Task | Owner | Status |
|---|---|---|
| T-1501 scope file + run script, smoke on an existing small module | claude | PROPOSED (after T-0604 GREEN) |
| T-1502 first real run on chronos3.py, ledger line | claude | PROPOSED |
| T-1503 add mutation run to the weekly report template | claude | PROPOSED |
