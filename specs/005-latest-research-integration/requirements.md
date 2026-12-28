# 005 Latest research integration — program requirements

## Status
PROPOSED (requirements confirmed by the owner on 2026-12-21; implementation not started)

## Source of decisions
- Plan: "最新研究の追加実装計画とSDD/TDD開発体系" (Claude Doc, 2026-12-21)
- Requirements interview: grilling-style question sheet Q1–Q48, all recommended answers adopted on 2026-12-21
- Governing rules: `AGENTS.md` v4.8. Where this file and AGENTS.md differ, AGENTS.md wins.
- PM document set (15 documents) and methodology gap audit: `pm/README.md`.

## 1. Goal
Raise the accuracy with which the platform can *test whether draws are predictable* by adding
2026 foundation models and methods. Improving Hit@±1 itself is not a mandatory target (Q1).
A model is DONE when it reaches runtime certification + six-game OOF evaluation + an independent
Judge decision; a REJECTED decision still counts as DONE and is recorded (Q2).

## 2. Scope
- Repository: `arumajirou/loto_forecast_platform` only (Q5).
- Pilot game: MiniLoto during P0/P1; all six games after gate G1 (Q3).
- Schedule baseline: 2026-12-22 → 2027-02-08, four phases P0–P3 with gates G0–G3 (Q4).

### Non-goals (Q6)
Commercial use, a public prediction service, fine-tuning of any foundation model, Chronos-3 text
steering, new exogenous variables (Q22), new hand-made features for tabular models (Q12).

## 3. Functional requirements

| ID | Requirement | Spec | Phase | Priority |
|---|---|---|---|---|
| FR-TS-01 | THE platform SHALL provide a `chronos-3-base` foundation provider (Chronos3Pipeline, zero-shot) as a new provider class. | 006 | P1 | P0 |
| FR-TS-02 | THE platform SHALL provide a TimesFM-3.0 provider as a new class; existing TimesFM-2.x providers stay unchanged (Q11). | 007 | P1 | P0 |
| FR-TS-03 | THE platform SHALL provide a Timestral-209M provider. Install source: `mistralai/timestral` on GitHub at the commit pinned in spec 008 (not on PyPI). | 008 | P1 | P0 |
| FR-TAB-01 | THE platform SHALL provide TabPFN-3.5 classification and regression using the existing exogenous-feature-platform outputs only (Q12). | 009 | P2 | P0 |
| FR-TAB-02 | THE platform SHALL provide Kumo-Tabular (structured-data-models). Numbers games use 10-class classification; Loto games use regression + PMF conversion (Q13). | 010 | P2 | P0 |
| FR-RES-01 | THE platform SHALL convert quantile outputs of any provider into an integer PMF and a Hit@±1-optimal point forecast through one shared function. | 011 | P1 | P0 |
| FR-RES-02 | THE platform SHALL provide retrieval-augmented forecasting with a validity gate that disables retrieval when it does not beat the non-retrieval forecast (Q14). | 012 | P2 | P0 |
| FR-RES-04 | WHEN any new model is evaluated, THE platform SHALL run two negative controls: a time-shuffled series and a uniform-random synthetic series (Q19). | 013 | P1 | P0 |

Unsuccessful models keep their provider and tests in the repository and are removed only from the
default run set (Q15). Model size rule: largest variant that fits NFR-02; Chronos-3 base (473M) is
the default and large (1.5B) is an extra verification slot (Q10).

Already present and therefore not re-specified here: `environments/toto2-4m-py312`,
`environments/tirex2-supported-py312`.

## 4. Evaluation requirements
- Protocol: current `docs/EVALUATION_PROTOCOL.md`, unchanged in this program (Q16) except item 5, updated on 2026-12-21 to make Hit@±1 primary (Q48, owner approved).
- Primary metric: Hit@±1 (AGENTS.md). Hits@7 and calibration non-inferiority SHALL always be reported as secondary metrics (Q48).
- Secondary metrics: MAE, MSE, RMSE, CRPS, PMF log loss (Q17; log loss already exists in `src/loto/evaluation/metrics.py`).
- Holdout: last 50 draws (`--holdout-size` default 50). Prospective: sealed before the draw, minimum 20, formal 50 evaluations. Periods are not re-cut for new models (Q18).
- Multiple comparisons: Holm correction; family = all models × games × metrics in one research cycle (Q20).
- Prospective registration only for models that pass G2 (Q21).
- A gain that also appears on a negative control is rejected.

## 5. Non-functional requirements
- NFR-01: Every Hugging Face model is pinned to a full 40-hex commit SHA through `specs/004-tsfm-revision-pins`. Revisions are resolved by a reviewed network operation, never invented.
- NFR-02: Peak VRAM ≤ 14 GB on the RTX 5070 Ti (16 GB).
- NFR-03: License class (commercial / research-only / gated) is recorded per model. Research-only models are used for personal research; public outputs contain code, specs, tests and sanitized summaries only — never weights or raw predictions (Q8, Q26).
- NFR-04: Runtime certification per AGENTS.md (load, inference, shape, finite, device, unload, GPU evidence).
- NFR-05: One isolated environment per heavy model under `environments/<name>-py313`, Python 3.13 (Q24).
- NFR-06: Weights stay in `~/.cache/huggingface`, never in the repository or backups (Q25).
- NFR-07: The local LLM and a forecast model never hold the GPU at the same time. Before a GPU forecast run the LLM server model is unloaded; the existing GPU supervisor does not do this yet, so an unload step SHALL be added (Q23).

## 6. Development process requirements
- Specs live in `specs/NNN-slug/` (requirements.md, design.md, test_plan.md, tasks.yaml, trace.csv, tasks/, context/). OpenSpec tooling is not installed; only its delta style (ADDED / MODIFIED / REMOVED) is used (Q31).
- Task cards: 1–3 files, diff ≤ 200 lines, context ≤ ~8k tokens (Q32). Template: `templates/task-card.md`.
- Language: headings, keys, signatures, acceptance and commands in English; purpose and background may be Japanese (Q30).
- Claude writes every failing test first; the local LLM never edits tests (test SHA-256 recorded in tasks.yaml) (Q33).
- Implementer: Qwen3-Coder-30B-A3B (fallback Qwen3.6-27B) via the existing LM Studio / llama.cpp + opencode setup (Q28, Q29).
- After 5 failed repairs, or when a change outside `allowed_paths` is needed, the implementer reports BLOCKED and Claude re-splits or implements (Q34).
- A separate Claude session reviews and re-runs every local-LLM diff (Q35). First-try pass rate is measured for two weeks before any target is set (Q36).
- Human approval is required only for: spec confirmation, gates G0–G3, PR merge (Q37).
- External skills (superpowers, etc.) are vendored into `.claude/skills/` at a pinned SHA; no global install (Q27).

## 7. Progress and history
- Source of truth for progress: each spec's `tasks.yaml`; one GitHub Issue per spec (Q38).
- One spec = one Draft PR; one commit per task (Q39).
- Weekly status appended to `docs/CURRENT_HANDOFF.md` every Monday (Q40).
- Detailed run ledger in the private `loto_forecast_evidence`; sanitized ledger (Run ID, status, hashes) in public `evidence/` (Q41).

## 8. Autonomous research loop (P3 only)
- Starts in P3 (from 2027-01-26) after P0–P2 (Q42).
- 10 minutes fixed per experiment, excluding LLM edit time; overruns are failures (Q43).
- The loop may edit only `experiments/<id>/strategy.py` (Q44).
- Unattended night runs via tmux / systemd user service; no push, PR or dependency change inside the loop (Q45).
- Routine next steps chosen by Qwen3.6-27B; new hypotheses added by Claude (Q46).
- Stop: 12 experiments per cycle, 120 minutes per session, or 12 consecutive experiments without a kept change (Q47).

## 9. Gates
See `roadmap.yaml`. G0 is the critical gate: the local LLM must complete one task card end to end.
