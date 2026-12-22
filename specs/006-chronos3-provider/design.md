# 006 Chronos-3 provider — design

## Structure (mirrors the Chronos-2 subprocess pattern)
```
src/loto/models/providers/chronos3.py      NEW  Chronos3Provider(FoundationProvider)
src/loto/models/providers/registry.py      MODIFIED  add "chronos-3-base": Chronos3Provider
scripts/run_chronos_3_provider.py          NEW  runner executed inside the isolated env
environments/chronos3-py313/pyproject.toml NEW  isolated runtime (Python 3.13)
```
Reference implementation: `ChronosProvider._run_chronos_2_provider` in
`src/loto/models/providers/chronos.py` and `scripts/run_chronos_2_provider.py`.
Difference from the reference: a separate class and module (Q11), a separate environment, more
quantile levels, quantiles kept on the provider, an injectable pipeline factory in the runner.

## Constants (runner and provider must agree)
```python
MODEL_ID = "chronos-3-base"
REPO_ID = "amazon/chronos-3-base"
REVISION = "<40-hex SHA resolved in T-0606>"
QUANTILE_LEVELS = [0.01, 0.05, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 0.95, 0.99]
FIXED_SEED = 42
FIXED_PREDICTION_LENGTH = 1
FIXED_CONTEXT_LENGTH = 2048
FIXED_BATCH_SIZE = 7
```

## Provider interface
```python
class Chronos3Provider(FoundationProvider):
    last_quantiles: np.ndarray | None        # shape (7, len(QUANTILE_LEVELS))
    last_quantile_levels: list[float] | None
    def validate_environment(self) -> dict[str, Any]   # checks env python + runner exist
    def load(self) -> "Chronos3Provider"                # validates revision (REQ-002); no weights loaded in-process
    def predict(self, history: pd.DataFrame) -> np.ndarray   # shape (7,)
    def inspect_properties(self) -> dict[str, Any]
```
- Python path: `ROOT / "environments" / "chronos3-py313" / ".venv" / "bin" / "python"`.
- Request JSON (schema_version 1): model_id, repo_id, revision, local_files_only=true, device, dtype "float32",
  seed, prediction_length, batch_size, context_length, quantile_levels, history (records of n1..n7, draw_date).
- Validation order in predict: columns (REQ-003) → NaN (REQ-004) → runner.
- Errors: `FoundationProviderError(status, message)`; statuses used: INVALID_REQUEST, DEPENDENCY_MISSING,
  PROVIDER_NOT_IMPLEMENTED, PROVIDER_EXECUTION_FAILED, INVALID_OUTPUT, plus any status returned by the runner.

## Runner interface
```python
def run_provider(request: dict[str, Any], pipeline_factory: Callable[[str, str], Any] | None = None) -> dict[str, Any]
def main(argv: list[str] | None = None) -> int     # --request PATH --response PATH; always exit 0 after writing a response
```
- Default factory: `Chronos3Pipeline.from_pretrained(snapshot_path, device_map=device)`.
- Response OK: status, repo_id, revision, snapshot_path, predictions [7], quantiles [7][Q], quantile_levels,
  device, peak_vram_bytes, properties {weight_path, weight_sha256, config_sha256}.
- Response error: status, message.

## Out of scope
Text steering, aggregation forecasts, covariates, fine-tuning, the 1.5B model.
