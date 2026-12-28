# Spec 020: Local-LLM delivery of the forecast corrections

Status: PROPOSED. Parent issue: 479. Child issues: 480 to 505, except 488 (owner decision).

## Purpose

A local 35B model (Qwen4) writes the corrections. It receives one small card at a time, with a frozen
test and only the code it needs. Scripts and independent reviewers make every decision about quality.

## Requirements

| ID | Requirement | Test |
|---|---|---|
| REQ-001 | THE backlog model SHALL cover every child issue of 479 except 488. | test_every_child_issue_except_the_owner_decision_has_a_task |
| REQ-002 | THE cards, the board and `tasks.yaml` SHALL be generated from the model, and a stale file SHALL fail a test. | test_generated_files_are_current |
| REQ-003 | WHEN a card names a missing path, a forbidden path, a wrong id, more than 3 files or a dependency cycle, THE tool SHALL reject the model. | test_invalid_model_is_rejected |
| REQ-004 | WHEN a frozen test differs from its recorded SHA-256, THE tool SHALL reject the model. | test_changed_red_test_is_rejected |
| REQ-005 | THE tool SHALL offer only `ready` cards whose dependencies are `done`. | test_next_offers_only_ready_cards_with_finished_dependencies |
| REQ-006 | THE context pack SHALL contain the rules, the card, the frozen test and only the named code lines. | test_pack_contains_rules_card_test_and_only_the_named_lines |
| REQ-007 | THE context pack SHALL have at most 32,000 characters. | test_ready_cards_fit_the_context_limit |
| REQ-008 | WHEN the working tree is not clean, THE tool SHALL refuse to start a card. | test_start_copies_the_test_and_needs_a_clean_tree |
| REQ-009 | WHEN a file outside `allowed_paths` or the frozen test was changed, THE check SHALL report BLOCKED. | test_check_blocks_forbidden_changes |
| REQ-010 | THE check SHALL report EXECUTED at most, never VERIFIED. | test_check_accepts_a_correct_card |

## Non-goals

- No correction of the issues themselves in this spec.
- No GPU run, database write, model download, holdout access or prospective access by the local LLM.
- No automatic merge and no automatic issue closing.
