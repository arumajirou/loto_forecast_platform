# Program 005 — execution ledger schema (実行履歴台帳)

Status: PROPOSED. Two tiers (Q41):

| Tier | Location | Content |
|---|---|---|
| Private (full) | `loto_forecast_evidence` repository | full commands, logs, raw metrics, paths |
| Public (sanitized) | `evidence/ledger.jsonl` in this repository | Run ID, task, status, hashes, summary metrics only |

Never in the public tier: credentials, local absolute paths under the user's home, raw predictions of
research-only licensed models, model weights, `.env` contents.

## Line format (one JSON object per line, append-only, failures kept)

| Field | Type | Required | Example / rule |
|---|---|---|---|
| `schema_version` | int | yes | `1` |
| `run_id` | str | yes | `20261223T101500Z-T0603-a1b2c3` (UTC time, task, 6-hex random) |
| `ts_utc` | str | yes | ISO-8601 |
| `spec` | str | yes | `006-chronos3-provider` |
| `task_id` | str | yes | `T-0603` |
| `kind` | enum | yes | `red`, `green_attempt`, `review`, `runtime_certification`, `evaluation`, `judge`, `gate` |
| `implementer` | str | review/judge | actor that implemented the task; must differ from `actor` |
| `actor` | str | yes | `claude`, `local-llm:qwen3-coder-30b-a3b`, `human`, `claude-reviewer` |
| `base_sha` / `head_sha` | str | yes | 40-hex |
| `command` | str | yes | exact command run |
| `exit_code` | int | yes | |
| `status` | enum | yes | one of the 7 AGENTS.md statuses |
| `test_hash_ok` | bool | green/review | recomputed SHA-256 equals tasks.yaml |
| `changed_paths` | list[str] | green/review | must be within `allowed_paths` |
| `repairs` | int | green | 0–5 |
| `first_try_pass` | bool | green | |
| `peak_vram_bytes` | int | runtime | |
| `metrics` | object | evaluation | e.g. `{"hit_pm1": 0.0, "hits7": 0.0, "holm_p": 0.0}` |
| `decision` | enum | judge | `ACCEPT`, `REJECT` |
| `evidence_sha256` | str | yes | SHA-256 of the private evidence bundle for this line |
| `note` | str | no | one sentence |

## Rules
- Status may change in `tasks.yaml` only when a ledger line backs it.
- VERIFIED requires a `kind: judge` or `kind: review` line by an actor different from the implementer.
- A rerun gets a new `run_id`; earlier lines are never edited or removed.
- Append and validate with `scripts/sdd/ledger.py` (spec 014, T-1404).
