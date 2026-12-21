---
name: forecast-sdd-orchestrator
description: Use for any loto forecast platform work (new model, research idea, feature, fix): routes the request through spec-driven + test-driven phases and names the skill for each phase.
---

# Forecast SDD/TDD Orchestrator

Always read AGENTS.md first; its rules win over this skill. Program requirements:
specs/005-latest-research-integration/requirements.md.

## Step 0: declare the phase
At the start of every request, state in one line which phase applies and which skills you load.

| Phase | Trigger | Skills | Output |
|---|---|---|---|
| 1 Intake | new model / paper / library | literature-review, forecast-model-intake | candidate entry: license, params, peak VRAM, I/O, HF revision, sources |
| 2 Spec | candidate accepted | forecast-spec-writer | specs/NNN-slug/requirements.md (EARS, REQ-IDs, tests) |
| 3 Design | spec approved by owner | writing-plans | design.md (typed signatures, errors, shapes, diff vs reference) |
| 4 Split | design done | forecast-task-splitter | tasks.yaml, tasks/T-xxxx.md, context/README.md, trace.csv |
| 5 Red | before implementation | test-driven-development | failing tests; test SHA-256 in tasks.yaml |
| 6 Green | implementation task | forecast-adapter-tdd (local LLM via opencode) | code passing done_when |
| 7 Verify | after Green | verification-before-completion, forecast-leakage-audit, forecast-independent-judge | status + ledger line |
| 8 Archive | VERIFIED | forecast-evidence-recorder | handoff updated |

## Task card rules
1-3 files, diff <= 200 lines, context <= ~8k tokens. Front matter per
specs/005-latest-research-integration/templates/task-card.md. English for headings, keys,
signatures, acceptance, commands; Japanese allowed for background. No vague words.

## Constraints
RTX 5070 Ti 16 GB, peak VRAM <= 14 GB, LLM unloaded before GPU runs, one environment per heavy model
(Python 3.13), HF revisions pinned via specs/004-tsfm-revision-pins, license class recorded.
Hit@±1 primary; Hits@7 and calibration non-inferiority always reported; Holm correction; shuffled and
uniform-random negative controls. Statuses: AGENTS.md only. Never mark VERIFIED without a Judge result.

## Independent judge (spec 014, G-5)
The model that implemented a task never reviews or judges it. Reviewer = a different Claude session or a
different model (implementer Qwen3-Coder-30B-A3B -> reviewer Claude or Qwen3.6-27B). The reviewer reads only
the card, the test output, the diff, trace.csv and the ledger; it recomputes test hashes
(`scripts/sdd/check_spec_trace.py`) and appends a `review` line with `implementer` set
(`scripts/sdd/ledger.py append`). VERIFIED is valid only when `check_verified` is true.
