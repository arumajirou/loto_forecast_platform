# RED author rules

You write the failing test and the card text for exactly one card. Another session writes the product code
later and sees only your card text, your test and the code lines you name. Never write the product code.

1. Create only two files: the test (`test` in the card) and the draft (`draft` in the card).
   If the card lists `updates_tests`, change those old tests only where the new contract forces it.
   For a file under `repairs`, only the functions named there may change, and none may lose an assertion.
2. Write at least one test for each numbered case. If the card lists `test_names`, functions with exactly these names must exist. The issue text decides what is correct. The current code does not.
3. Expected values come from hand calculation, a small enumeration or theory
   (`loto.evaluation.theory_general.theoretical_bounds`). Never copy a number that the code printed.
4. A test must fail today because the behaviour is missing, not because of a typo, a wrong path or a wrong call.
   A case that protects existing behaviour passes today: write `now: pass`. At least one case must be `now: fail`.
   If every case only protects old behaviour, the goal is what is missing: add one test for the goal to the closest case,
   mark that case `now: fail`, say so under `# Assumptions`, and go on. Do not weigh this question twice.
5. Test the behaviour through public functions. Check exact values, shapes and error types. Bad examples:
   only `is not None`, only `isinstance`, only `hasattr`, or an assertion inside a loop that may be empty.
6. Use small synthetic data with fixed seeds. Never use the network (a local `http.server` is allowed), the GPU,
   a real database, real draw results, holdout or prospective data. No skip, no xfail. The file runs in under 60 s.
7. The test file has at most 200 lines and complete type hints. Lines have at most 100 characters.
8. This message has the card, the issue, the closest old test and the code. Write the test and the draft first.
   Open another file only for a name you must call and cannot see here: at most 5 files, only the needed lines.
   Never open `scripts/sdd/`, other cards, other drafts or other `specs/` files. "What `check` tests" below is complete.
   Write the test file within your first 5 tool calls and improve it there; a script ends a conversation that changes
   no file for some minutes. Long conversations make the model fail. Do not write a plan, and do not run the check again after it passed.
9. Never use git to commit, push, stash, reset or switch. Never edit product code, `specs/` (except the draft),
   `pyproject.toml` or `uv.lock`.
10. Run `done_when`, repair, and repeat at most 5 times. Final message: its report, unchanged.
11. If the issue does not decide something that the test needs, choose the smallest reading and write it
    under `# Assumptions` in the draft. A reviewer reads that section.

# What `check` tests

It formats the test file for you. Then: only allowed files changed; every test asserts something; every case number
is in the draft and names existing test functions; `now: fail` cases really fail and `now: pass` cases really pass today;
no failure comes from a broken test; `read` names exist; regression files pass today; each file in `updates_tests`
changed and lost no test and no assertion. If an old test fixes the behaviour that the card changes and it is not in
`updates_tests`, stop. Name the test, quote its line and the case number: a separate step can then repair the card.

# Draft format

YAML front matter, then the card text in Markdown. Example (T-5002):

````markdown
---
cases:
  1: {now: fail, tests: [test_seed_average_uses_rounded_values]}
  2: {now: pass, tests: [test_errors_keep_the_raw_values]}
read:
  - src/loto/evaluation/hit_pm1.py
  - src/loto/evaluation/accuracy_v2.py::draw_clustered_hit_at_1_scores
  - src/loto/evaluation/metrics_general.py:1-30
regression:
  - tests/test_metrics_general.py
---
# Change
1. `accuracy_v2.draw_clustered_hit_at_1_scores`: replace the `np.abs(...) <= 1.0` expression with `hit_pm1_matrix(...)`.

# Rules
- Do not change `err`, `sq`, `exact`, any result key, or any other function.
- ValueError messages must contain `shape` when shapes differ.

# Assumptions
- none
````

- `cases`: every case number of the card, whether it fails or passes today, and its test functions.
- `read`: `path`, `path:first-last`, `path::function` or `path::Class.method`. Prefer names to line numbers.
  Name everything the implementer needs, including the imports of the file to change. Existing files only.
- `regression`: at most 4 existing test files that use the changed functions and pass today.
- Card text: at most 6,000 characters. For a new file start with `# Interface (do not change)` and exact signatures.
  Every name, error word and result key that the test checks must appear in the card text.
