# TDD: test contract

## Roles

| Step | Who | Output | Status limit |
|---|---|---|---|
| RED | Claude or a human, never the session that will implement | Test that fails for the right reason, frozen by hash | PROPOSED |
| GREEN | Local LLM, one card per fresh session | Smallest product change | EXECUTED |
| JUDGE | Another session or a human, with the diff and the test output | Accept or reject | VERIFIED |
| REFACTOR | Local LLM, as a new card with the same frozen tests | Same behaviour | EXECUTED |

## Writing a RED test (needs_red -> ready)

1. Take the `cases` of the card and the issue text. Write one test for each case.
2. Use hand-calculated numbers, small enumerations or known theory. Never copy the expected value from the code.
3. Use synthetic data only. No network, GPU, real draw results, holdout or prospective data.
4. Run the test on the current code. It must fail because the behaviour is missing, not because of a typo.
5. Write a throwaway solution outside the repository. The test must pass with it. Then delete the solution.
6. Run the neighbouring tests with that solution and list the files that use the
   changed functions in `regression`. Name files, not directories, so that `check` takes seconds.
7. Freeze it: `uv run --no-sync python scripts/sdd/backlog.py freeze T-xxxx path/to/test_file.py`.
8. Write `body` (exact signatures, rules, change locations), set `state: ready`, then render.

A frozen test changes only through a new freeze by the RED author, with the reason in the commit message.
The RED tests stay in `red/`, because a failing test under `tests/` would break the normal test run.
`start` copies the test to its final place, and the implementation is committed together with it.

## Gates of `check`

Test hash -> allowed paths -> ruff check -> ruff format -> mypy (new files and files in the mypy scope)
-> frozen test and regression tests. The first failure stops the check.

## First wave: evidence on base ae98f7f4

| Card | Before the change | With a throwaway solution |
|---|---|---|
| T-5001 | Import error, module missing | pass |
| T-5002 | 5 failed | pass |
| T-5003 | 5 failed | pass |
| T-5005 | 6 failed | pass |
| T-5091 | 4 failed | pass |

The neighbouring suites were run with and without the solution, and the results were the same.
Known failures without any product change, which are not part of a card:

- `tests/statsforecast/test_certify.py::test_missing_distribution_is_retained_as_partial_evidence`
- `tests/evaluation/test_taj21_resumable_campaign.py` passes alone (10 tests) but 9 of them fail when the whole
  `tests/evaluation` directory runs in one process. The cause was not investigated.
