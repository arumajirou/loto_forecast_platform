# 014 Quality gates — requirements

## Status
PROPOSED (owner approved starting G-1..G-5 on 2026-12-21; see `../005-latest-research-integration/pm/methodology-gap-audit.md`)

## Context
Closes the "verification of the verification" gaps found by the methodology audit: no secret scanner or
dependency audit in CI, no scoped type check, test files not hash-checked, judge not separated by rule,
no single evidence ledger.

## Requirements (EARS)

| ID | Requirement | Test |
|---|---|---|
| REQ-001 | THE CI workflow SHALL run detect-secrets 1.5.0 over all tracked files against `.secrets.baseline` and fail on any finding not in the baseline. | test_ci_has_quality_gate_steps |
| REQ-002 | THE CI workflow SHALL run pip-audit 2.10.1 over the locked requirements and fail only on vulnerabilities absent from `.github/pip-audit-baseline.txt`; a missing or invalid report SHALL fail the step. | test_new_vulnerability_fails, test_missing_or_invalid_report_fails_closed |
| REQ-003 | THE CI workflow SHALL run mypy on every path in `.github/mypy-scope.txt` and fail when a listed path is missing. | test_ci_has_quality_gate_steps |
| REQ-004 | THE trace checker SHALL report every requirement in a spec's requirements table that has no row in trace.csv (`REQ_WITHOUT_TEST`) and every trace row whose requirement is unknown (`UNKNOWN_REQ`). | test_requirement_without_trace_row, test_trace_row_with_unknown_requirement |
| REQ-005 | THE trace checker SHALL report every pytest name in trace.csv that is not defined in the spec's hashed test files (`TEST_NOT_FOUND`), ignoring rows whose test is not a pytest name. | test_trace_names_a_test_that_does_not_exist, test_non_test_rows_are_ignored |
| REQ-006 | THE trace checker SHALL report every hashed test file whose SHA-256 differs from tasks.yaml (`TEST_HASH_MISMATCH`) or that is missing (`TEST_FILE_MISSING`). | test_edited_test_file_is_a_hash_mismatch, test_missing_hashed_test_file |
| REQ-007 | THE trace checker CLI SHALL exit 0 with no findings, 1 with findings, 2 when a spec directory is invalid. | test_main_exit_codes |
| REQ-008 | THE ledger SHALL accept only lines that satisfy `pm/ledger-schema.md` (required fields, formats, kind-specific fields, no unknown fields). | test_valid_green_attempt, test_missing_required_field, test_invalid_values_rejected, test_green_attempt_requires_task_metrics, test_runtime_certification_requires_peak_vram |
| REQ-009 | WHEN a review or judge line names an actor equal to its implementer, THE ledger SHALL reject it; a judge line SHALL carry decision ACCEPT or REJECT. | test_review_by_the_implementer_is_rejected, test_review_requires_implementer, test_judge_requires_decision |
| REQ-010 | THE ledger SHALL reject values containing private home paths (public tier). | test_private_paths_rejected_for_public_tier |
| REQ-011 | THE ledger SHALL append one JSON line per valid entry, refuse invalid entries and duplicate run_id without changing the file, and read lines back unchanged. | test_append_writes_one_json_line_per_entry, test_append_refuses_invalid_entry_and_keeps_file, test_append_refuses_duplicate_run_id |
| REQ-012 | `check_verified(entries, task_id)` SHALL be true only when a VERIFIED review or judge line by an actor different from the implementer exists for that task. | test_check_verified_needs_independent_review |
| REQ-013 | THE ledger CLI SHALL provide `validate PATH` and `append PATH --json STR` with exit 0 on success and 1 on any invalid line. | test_main_validate, test_main_append |
| REQ-014 | Spec 006 SHALL pass the trace checker. | test_real_spec_006_is_consistent |
| REQ-015 | THE CI workflow SHALL run the trace checker on specs 006 and 014 after the scoped mypy step and before pytest, and the mypy scope SHALL include `scripts/sdd/check_spec_trace.py` and `scripts/sdd/ledger.py`. | test_ci_runs_trace_checker_on_specs_006_and_014, test_trace_gate_runs_between_mypy_and_pytest, test_mypy_scope_includes_sdd_scripts |

## Non-functional
- No new runtime dependency in `pyproject.toml` / `uv.lock`; CI tools run through pinned `uvx`.
- Checkers import only the standard library and PyYAML (already a dependency).

## Acceptance
`uv run pytest -q tests/sdd` exits 0, and the CI steps pass on the Draft PR (when Actions runs).
