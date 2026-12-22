# Program 005 — PM document set (index)

Status: PROPOSED. Scope: program `005-latest-research-integration` only.
Rule: where the repository already has an equivalent document, this set links to it and adds only
the program-specific part. Nothing here replaces `AGENTS.md` or `docs/unified-platform/*`.

## 1. Document map (15 documents)

| # | Document (JP) | Purpose | Location | Source of truth | Status |
|---|---|---|---|---|---|
| 1 | プロジェクト憲章 | goal, scope, success criteria, prohibitions | [charter.md](charter.md) + `AGENTS.md` v4.8 | AGENTS.md wins | NEW (program part) |
| 2 | 研究候補台帳 | candidate models / papers, adopt or reject reason | [`research/registry/candidates.yaml`](../../../research/registry/candidates.yaml) | this file | NEW |
| 3 | 要件定義書 | FR / NFR in EARS, acceptance | [`../requirements.md`](../requirements.md), `specs/NNN-*/requirements.md` | spec dirs | DONE (005, 006) |
| 4 | 基本設計書 | components, data flow, external interfaces | [basic-design.md](basic-design.md); platform-wide `docs/unified-platform/BASIC_DESIGN.md` | both | NEW (program part) |
| 5 | 詳細設計書 | signatures, errors, shapes, JSON contracts | [detailed-design.md](detailed-design.md); per spec `specs/NNN-*/design.md` | spec dirs for code | NEW (shared contracts) |
| 6 | ADR | decisions and rejected options | [`docs/ADR/ADR-004-latest-research-sdd-process.md`](../../../docs/ADR/ADR-004-latest-research-sdd-process.md) | docs/ADR | NEW |
| 7 | テスト計画書 | test levels, negative controls, statistics | [test-plan.md](test-plan.md); `docs/EVALUATION_PROTOCOL.md`; per spec `test_plan.md` | both | NEW (program part) |
| 8 | テスト仕様書（受入） | Given/When/Then mapped to pytest ids | [acceptance.feature](acceptance.feature); platform-wide `docs/ACCEPTANCE_TESTS.feature` | both | NEW |
| 9 | トレーサビリティ表 | REQ ↔ test ↔ task | `specs/NNN-*/trace.csv` | spec dirs | DONE (006) |
| 10 | WBS・工程管理表 | phases, specs, dates, gates | [schedule.yaml](schedule.yaml) (detail) + [`../roadmap.yaml`](../roadmap.yaml) (baseline) | schedule.yaml | NEW |
| 11 | 実装計画表 | task DAG, owner (Claude / local LLM), order | [implementation-plan.md](implementation-plan.md) + `specs/NNN-*/tasks.yaml` | tasks.yaml | NEW |
| 12 | タスクカード＋コンテキストパック | instruction sheet for the local LLM | [`../templates/`](../templates/), `specs/NNN-*/tasks/T-*.md` | spec dirs | DONE (template, 006) |
| 13 | リスク登録簿 | risks and mitigations | [`../risks.md`](../risks.md) | this file | DONE |
| 14 | 実行履歴台帳 | one line per attempt: Run ID, command, exit code, hashes | [ledger-schema.md](ledger-schema.md) → `evidence/ledger.jsonl` (public, sanitized); private ledger in `loto_forecast_evidence` | ledger files | NEW (schema) |
| 15 | 進捗報告・引き継ぎ | weekly status, blockers, next actions | [progress-report.md](progress-report.md) (template) → appended to `docs/CURRENT_HANDOFF.md` every Monday | CURRENT_HANDOFF.md | NEW (template) |

Supporting audit: [methodology-gap-audit.md](methodology-gap-audit.md) (which development methods are
implemented, partial or missing, with proposed additions G-1..G-5).

Planning records (background, not a source of truth):
[research-integration-plan.md](../planning/research-integration-plan.md) and
[requirements-questionnaire.md](../planning/requirements-questionnaire.md) (Q1..Q48 with decisions).

## 2. Reading order

- Owner (approval): charter → requirements → schedule → risks → gap audit.
- Claude (spec/test author): requirements → basic-design → detailed-design → test-plan → spec dir.
- Local LLM (implementer): only the task card and its context pack. Never this index.
- Reviewer / Judge: task card → test output → diff → trace.csv → ledger line.

## 3. Update rules

- Status words are the 7 AGENTS.md statuses only.
- A document changes only through a commit on the spec's Draft PR; one commit per task.
- `tasks.yaml` is the progress source; `schedule.yaml` is updated from it weekly, not by hand.
- Dates in `schedule.yaml` are planning estimates (Q4); a slip is recorded, never silently moved.
