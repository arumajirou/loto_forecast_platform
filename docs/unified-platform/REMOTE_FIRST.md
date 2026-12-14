# Remote-first batch delivery v4.9

This policy supersedes ZIP/manual per-fix delivery, not existing safety gates. Canonical rules: [AGENTS.md](../../AGENTS.md), original design and acceptance criteria. Master #409, PR #428. Sole repository: arumajirou/loto_forecast_platform. No alternate repository creation or delivery; sensitive evidence remains local.

| PR | Issue | Branch |
|---|---|---|
| #428 | #409 | docs/unified-platform-design-v41 |
| #431 | #410 | feat/unified-data-compatibility |
| #429 | #411 | feat/unified-harness |
| #430 | #412 | fix/harness-executor |
| #433 | #413 | fix/shared-gpu-lease |
| #432 | #414 | fix/bingo5-geometry |
| #434 | #415 | fix/strict-pmf-validation |
| #435 | #416 | feat/point-in-time-contract |
| #437 | #417 | feat/legacy-artifact-registry |
| #436 | #418–420 | feat/unified-feature-registry |
| #438 | #421 | feat/research-discovery |
| #440 | #422 | feat/unified-forecast-runtime |
| #439 | #423 | feat/independent-judge |
| #442 | #424 | feat/unified-observability |
| #441 | #425–427 | feat/unified-acceptance-delivery |

First batch: preserve U01/U02 and U03-EXEC candidates; format and recheck existing U03-LEASE/U04-PMF-native candidates, connect all callers, repair Bingo5 and PMF lifecycle/decoder/adapter, verify U02 parity and Executor. Independent tasks may run concurrently, one writer per tree. Initial local bridge covers only the already-applied two candidate patches; subsequent batch code must be implemented/reviewed before execution.

## Limited draft delivery gate for Runner remediation

Only existing Draft PR #441 may receive approved Runner-isolation remediation before permanent isolation is certified. Verify the canonical repository and single fetch/push destinations, current base and PR HEAD, approved path allowlist, candidate digest bound to a real scanner result, caller compatibility, targeted tests, Actions disabled and current Runner safety. Missing, stale or unknown evidence is BLOCKED. Keep sensitive logs local; publish only approved sanitized summaries. The policy guard is a pure preflight evaluator, not proof of evidence provenance or an automatic GitHub enforcement mechanism.

Permanent Runner isolation, independent Judge, final quality gates, original formal 48 acceptance conditions and separate explicit merge authorization remain required before final merge. Do not change main, Actions settings, Runner registration/settings or DB. Do not dispatch Actions. Do not reuse this exception for other PRs. Do not create another repository or transfer candidates to another repository when blocked. Read back the approved branch HEAD, paths and hashes after authorized delivery.

ChatGPT project instructions: require reading the latest AGENTS.md via GitHub at start. Codex/OpenCode use root AGENTS.md in the actual checkout; Claude uses CLAUDE.md import. Other agents explicitly inject the same text into their system/developer prompt and check tool availability. A URL alone is not enforcement. Until merge approval, explicitly fetch the rules branch; never overwrite existing harness rules.
