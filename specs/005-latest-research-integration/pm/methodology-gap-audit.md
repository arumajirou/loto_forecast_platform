# Methodology gap audit (program 005)

- Status: PROPOSED (audit result). Owner approved G-1..G-5 on 2026-12-21: G-1 and the judge rule are in place,
  G-2/G-5 tools are RED-tested in spec 014, G-4 is spec 015, G-3 lands with specs 011/013.
  Item 18 fixed: `docs/EVALUATION_PROTOCOL.md` now names Hit@±1 primary.
- Audited revision: branch `docs/latest-research-sdd-v1` on top of `origin/main` cfdc82c, 2026-12-21
- Method: read the source tree, CI workflows and docs at that revision. Every row cites a path.
  "未実装" means no matching code, config or test was found by the searches listed in §5.
- Not checked: whether GitHub Actions is enabled (the API returned 403 from this session), live runner state.

## 1. Summary

| 区分 | 件数 | 手法 |
|---|---|---|
| 実装済み | 6 | TDD, CI, GitOps, Evaluation-Driven, Observability, Experiment-Driven |
| 部分的 | 11 | SDD, ATDD/BDD, Property-Based, Differential, Contract-First, Design by Contract, DevSecOps, Agentic, Independent Judge, Evidence-Driven, Fault Injection |
| 未実装 | 4 | Mutation, Metamorphic, Fuzz, Formal Methods |
| 対象外 | 3 | Chaos Engineering, MDD/MDE, Event-Driven Architecture |

Top 5 additions (recommended order; see §3):
1. Secret scan + dependency audit + mypy in the main CI (AGENTS: missing scanner = BLOCKED).
2. Test-hash lock and REQ↔test trace check ("Converge" step of Spec Kit-style SDD).
3. Hypothesis properties for the PMF layer, decoding legality and quantile outputs.
4. Scoped mutation testing (mutmut) on new modules only, outside the PR gate.
5. Independent Judge run by a different model than the implementer, recorded in one evidence ledger.

## 2. Method-by-method audit

| # | Method | 状態 | Evidence (path) | Gap | 推奨 | 優先度 |
|---|---|---|---|---|---|---|
| 1 | TDD | 実装済み | Large pytest suite under `tests/`; CI gate `.github/check_pytest_failure_baseline.py` with `.github/pytest-failure-baseline.txt` (10 known failures); spec 006 RED tests with SHA-256 in `specs/006-chronos3-provider/tasks.yaml` | Test files are not hash-checked in CI, so an implementer could edit tests unnoticed | Add a test-hash check (G-1) | 高 |
| 2 | SDD | 部分的 | `specs/001-*`, `003-*`, `004-*`, `005-*`, `006-*`, `exogenous-feature-platform`; `docs/unified-platform/*` | No automated check that every REQ has a test and every test maps to a REQ ("converge") | Add `scripts/check_spec_trace.py` over `trace.csv` (G-2). Keep the format; do not adopt the Spec Kit / OpenSpec tool (decided Q-answers, ADR-004) | 高 |
| 3 | ATDD / BDD | 部分的 | `docs/ACCEPTANCE_TESTS.feature` (Japanese Gherkin) | Scenarios are not executable; no pytest-bdd | Keep Gherkin as human-readable acceptance; map each scenario to pytest node ids in `pm/acceptance.feature` instead of adding pytest-bdd | 中 |
| 4 | Property-Based (Hypothesis) | 部分的 | `hypothesis>=6.165.5` in dev deps (`pyproject.toml`); used in 1 file: `tests/run_lifecycle/test_hypothesis_properties.py` | Not used for numeric contracts (PMF, decoding, quantiles) | Add properties in specs 011/013 tests: PMF ≥0 and sums to 1; decoded numbers legal per game; quantiles non-decreasing (G-3). Latest PyPI 6.177.1; current pin is compatible | 高 |
| 5 | Mutation Testing | 未実装 | No mutmut / cosmic-ray config or workflow | Test strength of new code is unmeasured | mutmut 3.10.0 (Python ≥3.10, Linux) scoped to new modules (`chronos3.py`, PMF layer); run manually or nightly, record score in ledger; never a PR gate (G-4). New dev dependency → lock change needs approval | 中 |
| 6 | Differential Testing | 部分的 | Chronos-2/T5/Bolt runtime audits compare pinned outputs (`tests/test_chronos_*`); no "golden" fixtures (0 hits) | New providers are not compared against a reference | For each new provider: compare against `uniform`/frequency baselines on the same fixture; PMF layer vs a slow reference implementation | 中 |
| 7 | Metamorphic Testing | 未実装 | — | — | Time-shuffle negative control (spec 013) already acts as a metamorphic relation ("shuffling time must remove any edge"). Add no separate framework | 低 |
| 8 | Fuzz Testing | 未実装 | No atheris / fuzz tests | Runner JSON input is untrusted-ish | Use Hypothesis to generate malformed runner requests (cheaper than atheris) | 低 |
| 9 | Fault Injection | 部分的 | 2 references in harness (`src/loto/harness/loop/*`); U09 plans fault injection (`docs/unified-platform/IMPLEMENTATION_PLAN.md`) | Provider-level failures covered only by unit tests | Spec 006 already injects missing response / rc≠0. Extend the same pattern to every new provider | 中 |
| 10 | Contract-First | 部分的 | pydantic models in 162 source files; `docs/DATA_CONTRACT.md`, `docs/DATA_CONTRACTS.md` | Runner request/response JSON (schema_version 1) is described in prose only | Add JSON Schema files for runner request/response (detailed-design §3) and validate in tests | 中 |
| 11 | Design by Contract | 部分的 | `FoundationProviderError(status, …)` statuses; runner validation order in spec 006 | Pre/postconditions not stated per provider | Detailed design §2 states pre/postconditions for all new providers | 低 |
| 12 | Formal Methods | 未実装 | No TLA+/Alloy files | GPU exclusivity and one-writer worktree are safety-critical | Defer. Revisit only if a GPU/worktree race is observed. A small TLA+ model of the GPU lease is the candidate | 低 |
| 13 | CI/CD | 実装済み | `.github/workflows/ci.yml` (self-hosted `az-loto-gpu`, pinned actions, ruff format/lint baselines, full pytest baseline gate) + 9 more workflows | mypy runs only in `parameter-effectiveness-ci.yml`; no coverage floor | Add mypy (scoped to changed packages) to `ci.yml` (G-1) | 中 |
| 14 | DevSecOps | 部分的 | `.github/dependabot.yml` (weekly uv); gitleaks referenced in `scripts/verify_wave2_pr444.sh` and `docs/unified-platform/TEST_PLAN.md` only | No secret scanner and no dependency audit in CI. Locally no scanner is installed (this session used a temporary detect-secrets) | Add gitleaks (or detect-secrets) and pip-audit 2.10.1 to CI (G-1). Workflow edits go through a Draft PR; enabling Actions stays a separate approval | 高 |
| 15 | GitOps | 実装済み | AGENTS.md v4.8 "Git is the source of truth"; `docs/unified-platform/REMOTE_FIRST.md` | — | Keep | — |
| 16 | Trunk-Based | 部分的 | 1 spec = 1 Draft PR (decided); long-lived Draft PRs #428–#442 | Long-lived branches increase merge risk | Keep 1 spec = 1 PR, but merge each spec PR within its phase window (schedule.yaml) | 低 |
| 17 | AI-Assisted / Agentic | 部分的 | Harness loop: `src/loto/harness/loop/{controller,budget,resume,scheduler,state,workspace}.py`; skills `.claude/skills/forecast-*`; task cards in spec 006 | Local-LLM first-pass success rate and repair count are not collected | Record per task in the ledger (G-5); report weekly (pm/progress-report.md) | 高 |
| 18 | Evaluation-Driven | 実装済み | `docs/EVALUATION_PROTOCOL.md`; Holm in 8 source files; Diebold-Mariano/bootstrap in 34; negative controls in 15; prediction lock/seal in 125 | (fixed 2026-12-21) protocol item 5 now names Hit@±1 primary, Hits@7 + calibration as secondary | Done | — |
| 19 | Independent Judge | 部分的 | `src/loto/harness/loop/judge_evidence.py` checks evidence content and actor identity; its docstring says it does not verify OS isolation, authentication or the 48-item policy | Judge model is not separated from implementer by rule | Rule: Judge runs on a different model than the implementer (e.g. implementer Qwen3-Coder-30B-A3B, judge Claude or Qwen3.6-27B) and reads only test output + diff + spec (G-5) | 高 |
| 20 | Evidence-Driven | 部分的 | Many campaign-specific ledgers (`src/loto/*_campaign/*registry*`, `approval_authorization.py`); `evidence/` holds only `ci/` | No single per-task ledger for program 005 | `evidence/ledger.jsonl` with the schema in `pm/ledger-schema.md` (G-5) | 高 |
| 21 | Observability-Driven | 実装済み | OpenTelemetry in 9 files; MLflow in 29; `src/loto/harness/telemetry` | Stall detection for the autonomous loop is not specified | Add stall rule to P3 loop spec: no ledger line for 15 min → BLOCKED | 中 |
| 22 | Experiment-Driven | 実装済み | Rolling CV, sealed prospective (`docs/EVALUATION_PROTOCOL.md`), research batches | — | Keep; P3 loop limited to 12 experiments/cycle (AGENTS) | — |
| 23 | Characterization Testing | 部分的 | Existing Chronos runtime audits pin behaviour | — | REQ-012 in spec 006 already requires existing Chronos tests unchanged | — |
| 24 | Risk-Driven | 部分的 | `specs/005-latest-research-integration/risks.md` (R1–R8) | — | Keep; review weekly | — |
| 25 | Chaos Engineering | 対象外 | — | Single workstation, no service fleet | Do not adopt | — |
| 26 | MDD/MDE | 対象外 | — | No model-to-code generation need | Do not adopt | — |
| 27 | Event-Driven Architecture | 対象外 | GitHub webhooks exist (`tests/github_webhooks`) | — | No change | — |

## 3. Proposed additions as work packages

These are proposals. They become specs only after owner approval (spec-confirmation gate).

| ID | Package | Contents | Owner | Depends on | Proposed spec |
|---|---|---|---|---|---|
| G-1 | CI quality gates | gitleaks or detect-secrets, pip-audit, scoped mypy in `ci.yml` | claude | approval (workflow change) | 014-quality-gates |
| G-2 | Converge check | `scripts/check_spec_trace.py`: every REQ in requirements.md has ≥1 test in trace.csv; every listed test exists; test files match `test_hash` | claude (tests) → local-llm (impl) | — | 014-quality-gates |
| G-3 | Property tests | Hypothesis properties for PMF, decoding legality, quantile monotonicity | claude | specs 011, 013 | inside 011 / 013 |
| G-4 | Mutation testing | mutmut config scoped to new modules; manual/nightly; score in ledger | claude | G-2; dependency approval | 015-mutation-testing |
| G-5 | Judge + ledger | Judge-model separation rule, `evidence/ledger.jsonl` append script, first-pass success metric | claude | — | 014-quality-gates |

### Finding raised by G-1 (needs an owner decision)
pip-audit on `uv.lock` (2026-12-21) reports 190 advisories (171 unique) in 23 packages, e.g. pillow,
filelock, gitpython, tornado, transformers, torch, mlflow, aiohttp, cryptography, urllib3. They are frozen in
`.github/pip-audit-baseline.txt` so CI fails only on new ones. Upgrading is a separate lock change: torch
2.9.1 and transformers 4.57.6 are pinned for runtime certification, so a bulk upgrade can break certified
providers. Recommended: upgrade the low-risk libraries (pillow, filelock, urllib3, certifi, tornado,
aiohttp, gitpython, cryptography, sqlparse, werkzeug) in one PR, and torch/transformers only with re-certification.

## 4. Fit with the pasted 2026 comparison

The pasted recommendation ("Agentic SDD + TDD + Evaluation-Driven + Independent Judge + Evidence-Driven")
matches the program decisions already taken (Q1–Q48). The audit shows the weakest links are not the
development style but the **verification of the verification**: tests are not hash-locked in CI, the
judge is not separated by rule, and there is no secret scanner in CI. G-1, G-2 and G-5 close those.

## 5. Searches used (reproducible)

```
grep -rl "from hypothesis" tests src
grep -rn "mutmut\|cosmic-ray" pyproject.toml .github
grep -c mypy .github/workflows/*.yml
grep -rl "gitleaks\|detect-secrets\|pip-audit\|bandit\|codeql" .github pyproject.toml
grep -rli "judge" src scripts --include=*.py
grep -rli "holm" src ; grep -rli "negative.control\|shuffled" src
grep -rli "golden" tests ; grep -rli "metamorphic\|atheris\|fuzz" tests src
find . -name "*.tla" -o -name "*.als"
PyPI JSON API (2026-12-21): mutmut 3.10.0, hypothesis 6.177.1, pip-audit 2.10.1, pytest-bdd 9.0.1
```
