# 015 Mutation testing (scoped) — requirements

## Status
PROPOSED (owner approved starting G-4 on 2026-12-21). No mutation target exists yet: the first targets
(`src/loto/models/providers/chronos3.py`, spec 011 PMF layer) are created by T-0604 and spec 011.

## Context
Gap audit #5: test strength of new code is unmeasured. Mutation testing shows whether the RED tests
written by Claude actually catch wrong implementations by the local LLM.

## Requirements (EARS)

| ID | Requirement | Test |
|---|---|---|
| REQ-001 | THE project SHALL run mutmut 3.10.0 through `uv run --with mutmut==3.10.0` without adding it to `pyproject.toml` or `uv.lock`. | manual run evidence (T-1502) |
| REQ-002 | THE mutation run SHALL mutate only modules listed in `.github/mutation-scope.txt` and run only the tests named for each module. | manual run evidence (T-1502) |
| REQ-003 | WHEN a run finishes, THE operator SHALL append one ledger line (kind `evaluation`, metrics {killed, survived, timeout, score}) per module. | ledger validate |
| REQ-004 | Mutation runs SHALL NOT be a PR gate; they run manually or nightly on the workstation (CPU ≤ 8). | ci.yml has no mutmut step (review) |
| REQ-005 | WHEN a module's score is below 0.70, THE reviewer SHALL add tests for the surviving mutants before the module's task is VERIFIED. | review checklist |

## Non-functional
- Runs in a temporary copy (`mutants_dir` under the system temp directory), never writes inside the repository.
- One run ≤ 20 minutes per module; overruns are recorded as FAILED with the partial counts.

## Acceptance
First real run on chronos3.py after T-0604 is GREEN, recorded in the ledger with score and surviving mutants.
