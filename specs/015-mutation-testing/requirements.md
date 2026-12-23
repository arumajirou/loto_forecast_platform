# 015 Mutation testing (scoped) — requirements

## Status
PROPOSED (owner approved starting G-4 on 2026-12-21). The first target,
`src/loto/models/providers/chronos3.py`, exists since T-0604. The spec 011 PMF layer follows.

## Context
Gap audit #5: test strength of new code is unmeasured. Mutation testing shows whether the RED tests
written by Claude actually catch wrong implementations by the local LLM.

## Requirements (EARS)

| ID | Requirement | Test |
|---|---|---|
| REQ-001 | THE project SHALL run mutmut 3.10.0 through `uv run --with mutmut==3.10.0` without adding it to `pyproject.toml` or `uv.lock`. | manual run evidence (T-1502) |
| REQ-002 | THE mutation run SHALL mutate only modules listed in `.github/mutation-scope.txt` and run only the tests named for each module. | test_run_target_limits_mutation_to_the_target, manual run evidence (T-1502) |
| REQ-003 | WHEN a run finishes, THE operator SHALL append one ledger line (kind `evaluation`, metrics {killed, survived, timeout, score}) per module. | ledger validate |
| REQ-004 | Mutation runs SHALL NOT be a PR gate; they run manually or nightly on the workstation (CPU ≤ 8). | ci.yml has no mutmut step (review) |
| REQ-005 | WHEN a module's score is below 0.70, THE reviewer SHALL add tests for the surviving mutants before the module's task is VERIFIED. | review checklist |
| REQ-006 | THE scope parser SHALL read one `<module path> <test path> [<test path>...]` entry per line, skip blank and `#` lines, and raise ValueError naming the line number for any other line. | test_parse_scope_reads_module_and_tests, test_parse_scope_rejects_bad_lines, test_repository_scope_lists_existing_files |
| REQ-007 | THE summary SHALL contain killed, survived, timeout and score, where score = (killed + timeout) / (total - skipped) rounded to 4 places, and SHALL be refused when no mutant was checked. | test_summarize_counts_and_score, test_summarize_rejects_a_run_without_mutants |
| REQ-008 | THE runner SHALL execute the pinned mutmut commands in a temporary copy outside the repository, leave the repository unchanged, remove the copy, and fail when a command exits non-zero. | test_run_target_uses_a_temporary_copy, test_run_target_commands_are_pinned, test_run_target_fails_on_nonzero_exit |
| REQ-009 | THE runner CLI SHALL print one JSON line per module, exit 0 even when mutants survive, exit 1 when a run fails, and refuse more than 8 children. | test_main_prints_one_json_line_per_module, test_main_reports_failure, test_main_rejects_more_than_eight_children |
| REQ-010 | THE weekly report template SHALL contain a mutation score table between the models table and the blockers. | test_report_template_has_mutation_table, test_report_template_keeps_existing_sections |

## Non-functional
- Runs in a temporary copy under the system temp directory, never writes inside the repository.
- One run ≤ 20 minutes per module; overruns are recorded as FAILED with the partial counts.

## Acceptance
First real run on chronos3.py after T-0604 is GREEN, recorded in the ledger with score and surviving mutants.
