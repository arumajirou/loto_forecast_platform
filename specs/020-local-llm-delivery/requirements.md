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
| REQ-011 | WHEN a RED test asserts nothing, is skipped, fails for a reason other than the missing behaviour, or does not match its case map, THE tool SHALL refuse it. | test_weak_or_broken_tests_are_refused |
| REQ-012 | WHEN a RED draft misses a case, names a missing path or hides its assumptions, THE tool SHALL refuse it. | test_incomplete_drafts_are_refused |
| REQ-013 | WHEN a RED author changes a product file, THE tool SHALL refuse the card. | test_red_author_must_not_touch_product_code |
| REQ-014 | WHEN a RED author updates an old test, THE tool SHALL refuse removed tests and fewer assertions. | test_an_updated_old_test_must_not_become_weaker |
| REQ-015 | THE tool SHALL measure after each implementation how many small code errors the RED test finds. | test_mutants_measure_how_strict_the_test_is |
| REQ-016 | THE automatic run SHALL save a failed change as a patch, undo it and continue. | test_auto_script_undoes_a_failed_card_and_stops |
| REQ-017 | WHEN the LLM server keeps failing on one card, THE automatic run SHALL undo and postpone it, and stop only when the next card fails the same way. | test_auto_script_postpones_a_card_with_llm_errors |
| REQ-018 | WHEN a frozen test turns out to be wrong, THE tool SHALL return the card to needs_red and keep its goal and cases. | test_reopen_makes_a_ready_card_need_a_new_test |
| REQ-019 | WHEN two cards use tests with the same file name, THE tool SHALL keep a separate frozen copy for each card. | test_equal_file_names_of_two_cards_keep_their_own_frozen_test |
| REQ-020 | WHEN a card fails, THE automatic run SHALL let the local LLM repair the card in a new session and try the card again. | test_auto_script_repairs_a_card_and_tries_it_again |
| REQ-021 | WHEN a repair touches the goal, a case or another locked field, THE tool SHALL refuse it. | test_repair_cannot_loosen_a_card |
| REQ-022 | THE tool SHALL accept at most one repair per stage and two per card, and record each in the model. | test_a_card_is_repaired_once_per_stage_and_twice_at_most |
| REQ-023 | WHEN a repair opens an old test, THE tool SHALL refuse changes outside the functions that the repair names. | test_repair_opens_only_the_named_old_test |
| REQ-024 | WHEN a conversation changes no file for a set time, THE automatic run SHALL end it and try once more in a new one. | test_auto_script_ends_a_conversation_that_writes_nothing |
| REQ-025 | WHERE a short thinking level is set, THE automatic run SHALL use it only for the first try and keep every check. | test_auto_script_thinks_briefly_only_on_the_first_try |
| REQ-026 | WHEN a conversation ends or is interrupted, THE automatic run SHALL stop all of its processes and confirm it before it undoes changes. | test_auto_script_stops_the_whole_conversation |
| REQ-027 | WHEN a conversation of an earlier run still works in the folder, THE automatic run SHALL not start, and SHALL leave other OpenCode windows alone. | test_auto_script_waits_for_an_old_conversation_but_not_for_a_manual_one |
| REQ-028 | WHEN the code of a card passes its own checks, THE automatic run SHALL also run the tests of all finished cards, and SHALL refuse code that breaks one which passed before. | test_auto_script_refuses_code_that_breaks_an_older_card |
| REQ-029 | WHEN a run ends with new commits, THE automatic run SHALL run every test once and report the failures that its first commit did not have. | test_auto_script_reports_what_the_batch_broke_elsewhere |
| REQ-030 | THE comparison with older code SHALL not count failures that the older code has too. | test_failures_from_before_the_card_do_not_count |
| REQ-031 | THE comparison with older code SHALL give the tests no database address and no GPU. | test_older_tests_get_no_database_address |
| REQ-032 | WHEN a file appears after the check has started, is larger than 1 MB or is binary, THE batch script SHALL undo the card instead of committing it. | test_auto_script_does_not_commit_stray_or_huge_files |
| REQ-033 | THE batch script SHALL run conversations and checks without a display and SHALL ignore the suspend signal of Ctrl+Z. | test_auto_script_cannot_be_paused_and_hides_the_screen |
| REQ-034 | WHEN a card lists `test_names`, THE RED check SHALL refuse a test file without these functions. | test_names_that_the_card_asks_for_must_exist |

## Non-goals

- No correction of the issues themselves in this spec.
- No GPU run, database write, model download, holdout access or prospective access by the local LLM.
- No automatic merge and no automatic issue closing.
