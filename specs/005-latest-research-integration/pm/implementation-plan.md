# Program 005 — implementation plan (実装計画表)

Status: PROPOSED. Progress source of truth: each spec's `tasks.yaml`. Calendar: `schedule.yaml`.

## 1. Spec DAG

```
006 Chronos-3 ──┐
007 TimesFM-3.0 ├──▶ 011 PMF layer ──▶ 013 negative controls ──▶ G1
008 Timestral ──┘          │
                           ▼
009 TabPFN-3.5 ──┐    012 RAF gate
010 Kumo ────────┴────────▶ six-game evaluation + Judge ──▶ G2 ──▶ P3 loop ──▶ G3
014 quality gates (proposal) runs in parallel from P0
```

## 2. Standard task pattern per spec (same IDs as 006)

| Task | Work | Owner | Typical files | Done when |
|---|---|---|---|---|
| T-NN01 | failing tests (RED) + test SHA-256 | claude | `tests/...` (2 files) | tests fail for the missing module only |
| T-NN02 | isolated environment | claude | `environments/<name>-py313/` | `uv lock` + import smoke in that env |
| T-NN03 | runner | local-llm | `scripts/run_<name>_provider.py` | runner tests pass |
| T-NN04 | provider | local-llm | `src/loto/models/providers/<name>.py` | provider tests pass |
| T-NN05 | registry entry | local-llm | `src/loto/models/providers/registry.py` | registry test passes |
| T-NN06 | HF revision + file hashes | claude | runner constants, spec 004 pins | reviewed network read |
| T-NN07 | GPU smoke | human | — | ledger line with peak VRAM and unload |
| T-NN08 | independent review | claude-reviewer | — | Judge result hash in ledger → VERIFIED |

Non-provider specs (011, 012, 013, 014) use T-NN01 (RED), T-NN03..05 (GREEN, local LLM), T-NN08 (review).

## 3. Owner split

| Owner | Writes | Never writes |
|---|---|---|
| claude | requirements, design, tests, task cards, environments, pins | — |
| local-llm | files listed in the card's `allowed_paths` | tests, lock files, pyproject, other envs |
| human | GPU smoke runs, approvals | — |
| claude-reviewer | review report, ledger line | the code it reviews |

## 4. Per-task loop (local LLM)

1. Read the card and context pack only.
2. Run `done_when`; read failures.
3. Smallest change; re-run. Max 5 repairs (AGENTS).
4. Report in the `forecast-adapter-tdd` format (STATUS, CHANGED_FILES, COMMAND, EXIT_CODE, TEST_TAIL, BLOCKER).
5. Reviewer re-runs `done_when`, checks test hashes, checks diff stays in `allowed_paths`, appends ledger line.

## 5. Metrics collected per task (gap-audit G-5)

`first_try_pass` (bool), `repairs` (0–5), `diff_lines`, `context_tokens`, `wall_minutes`, `final_status`.
No target is set for the first two weeks (Q36); the weekly report shows the raw numbers.

## 6. Commit and PR rules
One spec = one Draft PR; one commit per task with the task ID in the message
(`feat(T-0603): chronos3 runner`). Merge only after the owner approves the PR.
