# Chronos-3 isolated runtime

Runtime for `scripts/run_chronos_3_provider.py` (spec `specs/006-chronos3-provider`, task T-0602).
It pins `chronos-forecasting==3.0.0` independently from the repository root and from
`environments/chronos2-py313`.

The provider expects the interpreter at `environments/chronos3-py313/.venv/bin/python`.

`uv.lock` is committed. `exclude-newer` in `pyproject.toml` keeps packages uploaded after
2026-12-20 out of the lock. On the target host, run:

```bash
cd /absolute/path/to/loto_forecast_platform/environments/chronos3-py313
uv sync --frozen --python 3.13
```

Model weights are not downloaded by these commands. The runner only reads the local snapshot of
`amazon/chronos-3-base` at the revision pinned in the runner, and never uses the network.
