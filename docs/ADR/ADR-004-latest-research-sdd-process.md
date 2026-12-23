# ADR-004 最新研究追加のSDD/TDD開発方式（ローカルLLM実装）

Status: Proposed (2026-12-21, program 005)

## Context
Program 005 adds five foundation models and three methods. Implementation is done by a local LLM
(Qwen3-Coder-30B-A3B) whose success depends on narrow, unambiguous instructions. A pasted 2026 method
comparison recommends Agentic SDD + TDD + Evaluation-Driven + Independent Judge + Evidence-Driven.

## Decision
1. Spec-driven: `specs/NNN-slug/` with EARS requirements, typed design, task cards, trace.csv.
2. Test-driven: Claude writes failing tests first; their SHA-256 is recorded; the local LLM never edits tests.
3. One model = new provider class + isolated runner + isolated environment; existing providers unchanged.
4. Independent review by a different session or model than the implementer before VERIFIED.
5. Evidence: append-only ledger, public sanitized tier and private full tier.
6. Do not install GitHub Spec Kit or OpenSpec tooling. Keep a compatible folder format
   (requirements ≈ spec, design ≈ plan, tasks.yaml ≈ tasks) and add only a "converge" check (trace + test hash).

## Rejected options
- Adopting Spec Kit / OpenSpec CLI now: adds a second source of truth and agent-specific prompts the local
  LLM does not need; revisit if the converge check proves insufficient.
- pytest-bdd for executable Gherkin: low value over plain pytest ids for a single-owner project.
- Whole-repo mutation testing in the PR gate: too slow on the self-hosted runner; scoped, report-only instead.
- Letting the local LLM write tests: removes the independent oracle that makes its output checkable.

## Consequences
Spec authoring cost moves to Claude; the local LLM's tasks stay within 1–3 files. Quality-gate additions
(secret scan, dependency audit, scoped mypy, trace/test-hash check, ledger) are proposed as spec 014 and
need owner approval. See `specs/005-latest-research-integration/pm/methodology-gap-audit.md`.
