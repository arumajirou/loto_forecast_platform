# TimesFM-3.0 isolated runtime

Runtime for the TimesFM-3.0 runner (spec `specs/007-timesfm3-provider`). It is separate from the repository root and from
the other model environments.

`uv.lock` is committed. `exclude-newer` in `pyproject.toml` keeps packages uploaded after
2026-12-20 out of the lock. On the target host, run:

```bash
cd /absolute/path/to/loto_forecast_platform/environments/timesfm3-py313
uv sync --frozen --python 3.13
```

The weights are for research only. Model weights are not downloaded by these commands. The runner only reads the local snapshot
at the revision pinned in the spec.
