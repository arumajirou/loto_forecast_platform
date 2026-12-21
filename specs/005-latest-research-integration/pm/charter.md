# Program 005 — project charter (プロジェクト憲章)

Status: PROPOSED. This charter adds program-specific items to `AGENTS.md` v4.8 and never overrides it.
Proposing additions to AGENTS.md itself needs a separate owner approval.

## Purpose
2026年の基盤モデル・手法を追加し、「抽選が予測可能かどうか」を検証する力を上げる。
Hit@±1 の改善そのものは必須目標ではない（Q1）。公平な抽選は予測不能でありうる。

## Success criteria (program DONE)
1. Each P0 model (Chronos-3, TimesFM-3.0, Timestral, TabPFN-3.5, Kumo-Tabular) reaches runtime
   certification, six-game OOF evaluation and an independent Judge decision. REJECTED counts as done (Q2).
2. PMF layer (011), RAF gate (012) and negative controls (013) are VERIFIED.
3. Gate G0 passed: the local LLM completed at least one task card alone.
4. Gate G3 report includes the local-LLM first-try pass rate.

## Scope / non-goals
See `../requirements.md` §2. Non-goals: commercial use, public prediction service, fine-tuning,
text steering, new exogenous variables, new hand-made tabular features.

## Roles

| Role | Who | Decides | Never does |
|---|---|---|---|
| Owner | tajima | spec confirmation, gates G0–G3, PR merge | — |
| Spec/test author | Claude | requirements, design, task split, failing tests | merge, push to main |
| Implementer | local LLM (Qwen3-Coder-30B-A3B; fallback Qwen3.6-27B) | code inside `allowed_paths` | edit tests, add dependencies |
| Reviewer / Judge | separate Claude session or different model | VERIFIED / FAILED per task | judge its own implementation |
| Research loop (P3) | Qwen3.6-27B | routine next experiment | push, PR, dependency change |

## Constraints
RTX 5070 Ti 16 GB (peak VRAM ≤ 14 GB), one isolated env per heavy model (Python 3.13), HF revisions
pinned to full SHA, research-only licensed outputs never public, LLM unloaded before GPU forecast runs.

## Prohibitions (from AGENTS.md / CLAUDE.harness.md, repeated for the program)
No main push, force push, merge, release, Actions enabling, destructive git or DB commands, driver/CUDA
changes, credential exposure, or claim of unexecuted success.
