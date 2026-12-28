# MDD: model-driven development

"MDD" means model-driven development here. One YAML model is edited; everything else is generated.

```text
model/backlog.yaml  --render-->  cards/T-xxxx.md, board.md, tasks.yaml
model/red_hashes.yaml (written by freeze)  --render-->  test_hash in the card and in tasks.yaml
model/backlog.yaml  --github_sync-->  issue comments, sub-issues, Projects fields
```

## Metamodel

| Element | Fields | Constraint |
|---|---|---|
| Issue | number, priority, wave, context, depends_on, title | At least one task |
| Task | id, issue, state, title, depends_on, creates, edits, read, test, regression, goal, cases, body, notes, owner | id = 5000 + (issue - 480) * 10 + n |
| RED test | file name, SHA-256 | Exists for every `ready` and `done` task |

`read` accepts `path`, `path:first-last`, `path::function` or `path::Class.method`. Names survive earlier cards; line
numbers do not. `updates_tests` lists old tests that the RED author replaces. `red_wait` holds a card back until the
operator did what it says. `creates` are new files, `edits` are existing files; together 1 to 3.

## State machine

| State | Meaning | Who moves it on |
|---|---|---|
| needs_red | Goal and cases exist, no test | RED author writes and freezes the test, writes `body` -> ready |
| ready | The local LLM may start when dependencies are done | `check` passes -> done |
| needs_owner | Decision, permission or dependency file | Operator |
| needs_runtime | Real GPU, database or network run | Operator |
| done | Passed `check` and committed (EXECUTED). `reviewed: true` after an independent review (VERIFIED) | Final |

## Change procedure

1. Edit `model/backlog.yaml` only.
2. Run `uv run --no-sync python scripts/sdd/backlog.py render`.
3. Run `uv run --no-sync pytest -q tests/sdd/test_backlog.py`. A stale generated file fails here.
4. After the merge, run `uv run --no-sync python scripts/sdd/github_sync.py --apply`.

Never edit a generated file. Update the line ranges in `read` when an earlier card moved the code.
