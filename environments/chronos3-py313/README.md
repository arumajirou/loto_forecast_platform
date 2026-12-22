# Chronos-3 isolated runtime

Isolated Python 3.13 environment for `amazon/chronos-3-base`, run by
`scripts/run_chronos_3_provider.py` through `Chronos3Provider`
(see `specs/006-chronos3-provider/`).

Status: T-0602 (pyproject only). No lockfile, no install, and no model weights
have been produced or downloaded in this change.

## Pins

- `chronos-forecasting>=3.0` (from `specs/006-chronos3-provider/requirements.md`).

## Open items (human decision required before `uv lock`)

- `torch`, `transformers`, `huggingface-hub`, `safetensors`, `pandas`, `numpy`
  are intentionally not pinned here. The Chronos-2 environment pins are not
  copied, because they were chosen for `chronos-forecasting==2.3.1` and have
  not been checked against Chronos-3.
- The reviewed `uv.lock` and its SHA-256 are required before runtime
  certification (T-0607).

## Target-host commands (run later, after the pins above are decided)

```bash
cd /absolute/path/to/loto_forecast_platform/environments/chronos3-py313
uv lock --python 3.13 2>&1 | tee /absolute/path/to/logs/chronos3-uv-lock.log
uv sync --frozen --python 3.13 2>&1 | tee /absolute/path/to/logs/chronos3-uv-sync.log
```
