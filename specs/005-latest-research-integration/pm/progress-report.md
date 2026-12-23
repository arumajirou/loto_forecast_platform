# Program 005 — weekly progress report template (進捗報告)

Append one filled copy to `docs/CURRENT_HANDOFF.md` every Monday (Q40). Numbers come from
`specs/*/tasks.yaml` and `evidence/ledger.jsonl`, never typed from memory.

```markdown
## Program 005 weekly status — YYYY-MM-DD (week N of 7)

- Phase / next gate: P? / G? on YYYY-MM-DD — on track | at risk | slipped (reason)
- Heads: branch <name> @ <short sha>; Draft PRs: #...

### Tasks this week
| Spec | Task | Owner | Status | Ledger run_id |
|---|---|---|---|---|

### Local LLM metrics (raw, no target until week 3 — Q36)
- Cards attempted: N; first-try pass: N (x%); median repairs: N; BLOCKED: N
- Card types with low first-try pass (candidates for rewriting the card format): ...

### Models
| Model | Runtime cert | Peak VRAM | OOF Hit@±1 | Neg. controls | Judge |
|---|---|---|---|---|---|

### Mutation score
| Module | Killed | Survived | Timeout | Score | >= 0.70 | Ledger run_id |
|---|---|---|---|---|---|---|

### Blockers (owner action needed first)
- ...

### Risks changed (risks.md ids)
- ...

### Next week
- ...
```
