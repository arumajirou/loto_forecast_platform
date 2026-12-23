# Dependency security upgrade 2026-12 — re-certification runbook

Status: EXECUTION_PENDING (code and lock changed; GPU re-certification not yet run).
Owner decision 2026-12-21: upgrade every package with a known advisory, including torch and transformers.

## 1. What changed (root environment only)

| Package | Before | After | Why |
|---|---|---|---|
| torch | 2.9.1 | 2.15.0 | 5 advisories; 2.16.0 rejected (see §4) |
| transformers | 4.57.6 | 5.27.1 | 9 advisories (major version) |
| huggingface-hub | 0.36.2 | 2.8.0 | required by transformers ≥ 5.27 (major version) |
| neuralforecast | 3.2.0 | 3.4.1 | 3.2.0 caps pytorch-lightning < 2.6.0, which has advisories |
| pytorch-lightning / lightning | 2.5.6 / 2.6.5 | 2.6.6 / 2.6.6 | advisories |
| chronos-forecasting (tsfm extra) | 2.3.1 | 3.0.0 | follows transformers 5 |
| pillow, filelock, gitpython, tornado, mlflow, aiohttp, cryptography, urllib3, certifi, sqlparse, werkzeug, ray, msgpack, multidict, pyasn1, graphql-core, accelerate, setuptools, opentelemetry-* | various | latest fixed | advisories |

pip-audit 2.10.1 on the locked requirements: **171 unique advisories in 23 packages → 0**.
Isolated environments under `environments/*` have their own locks and are **not** changed by this upgrade.

## 2. Verified here (CPU container, 2026-12-21)

| Check | Command | Result |
|---|---|---|
| Lock consistent | `uv lock --check` | exit 0 |
| Dependency audit | `pip-audit -r <uv export> --disable-pip --no-deps` | No known vulnerabilities |
| Full pytest baseline gate | `python .github/check_pytest_failure_baseline.py --baseline .github/pytest-failure-baseline.txt` | PASS; only the 4 baseline failures |
| Smoke (CPU) | `python scripts/deps/post_upgrade_gpu_smoke.py --device cpu --output /tmp/smoke.json` | PASS |

Not verified here: any GPU run (no GPU in this container), the self-hosted CI run.

## 3. On the RTX 5070 Ti workstation (owner)

One pull plus one script, then the existing certification scripts:

```bash
git fetch origin && git switch chore/deps-security-upgrade && git pull --ff-only
uv sync --frozen --extra api --extra dev --extra postgres
# stop the LM Studio / llama.cpp model first (GPU exclusive)
uv run python scripts/deps/post_upgrade_gpu_smoke.py --device cuda --output "$HOME/loto-evidence/deps-2026-12/smoke-gpu.json"
```
Expected: `"status": "PASS"`, device capability `[12, 0]`, torch CUDA 13.2 wheels (driver 595.112.07 is new enough).

Then re-run the runtime certifications that used the root environment with the old versions:

| Lane | Script | Note |
|---|---|---|
| AutoFreTS | `scripts/run_auto_frets_runtime_certification.sh --repo-root … --request … --output-root …` | contract still expects neuralforecast 3.2.0 → fails closed until updated |
| AutoSegRNN | `scripts/run_auto_segrnn_runtime_certification.sh …` | same |
| AutoTimeLLM | `scripts/run_auto_timellm_runtime_certification.sh …` | same; also uses transformers |
| AutoSCINet | `src/loto/neuralforecast/auto_scinet/contracts.py` `TARGET_NEURALFORECAST_VERSION` | same |
| NeuralForecast DB runtime | `scripts/verify_neuralforecast_db_runtime.py` (see `docs/NEURALFORECAST_DB_RUNTIME_VERIFICATION.md`) | re-run |

The neuralforecast version contracts (`expected_neuralforecast_version = "3.2.0"`) are intentionally left
unchanged in this PR: workers refuse to run on 3.4.1 until a GPU certification passes. After each lane passes,
a follow-up commit changes that lane's contract to `3.4.1` together with its new evidence.

## 4. Known incompatibility found

torch 2.16.0 rejects a float `step_size` in `StepLR` ("Expected positive integer step_size").
neuralforecast 3.4.1 (latest) passes `10e7` (float) when `num_lr_decays = -1`, so four tests failed on 2.16.0
(`tests/auto_campaign/test_runner_automodel_identity.py` ×3,
`tests/runtime_validation/test_runtime_validation_contracts.py::test_autohint_worker_fixed_hint_predicts_7_positions`).
torch 2.10–2.15 do not have the check (verified in the upstream source at each tag). torch 2.15.0 has no known
advisory, so it is pinned. Revisit torch 2.16+ after neuralforecast casts `lr_decay_steps` to int.

## 5. Rollback
Revert the PR commit (restores pyproject.toml, uv.lock and workflow pins). No data, weights or databases are touched.
