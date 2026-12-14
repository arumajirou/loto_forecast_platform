# Remote-first batch delivery v4.8

This policy supersedes ZIP/manual per-fix delivery, not existing safety gates. Canonical rules: [AGENTS.md](../../AGENTS.md), original design and acceptance criteria. Master #409, PR #428. Private evidence exchange is transport, not a replacement implementation repository.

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

First batch: preserve U01/U02 and U03-EXEC candidates; format and recheck existing U03-LEASE/U04-PMF-native candidates, connect all callers, repair Bingo5 and PMF lifecycle/decoder/adapter, verify U02 parity and Executor. Independent tasks may run concurrently, one writer per tree. Initial local bridge covers only the already-applied two candidate patches; subsequent batch code must be implemented/reviewed before execution. Runner gate remains blocked for public source.

ChatGPT project instructions: require reading this branch's AGENTS.md via GitHub at start. Codex/OpenCode use root AGENTS.md in the actual checkout; Claude uses CLAUDE.md import. Other agents explicitly inject the same text into their system/developer prompt and check tool availability. A URL alone is not enforcement. Until merge approval, explicitly fetch the rules branch; never overwrite existing harness rules.
