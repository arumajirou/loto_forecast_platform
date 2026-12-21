# Program 005 — detailed design: shared contracts (詳細設計書)

Status: PROPOSED. Per-model code design lives in each `specs/NNN-*/design.md`; this file fixes the
contracts that every spec must share so the local LLM never has to invent them.
Platform-wide detail: `docs/DETAILED_DESIGN.md`, `docs/unified-platform/DETAILED_DESIGN.md`.

## 1. Provider contract (all new TS providers: 006, 007, 008)

```python
class <Name>Provider(FoundationProvider):
    last_quantiles: np.ndarray | None        # shape (P, Q), float, non-decreasing along axis 1
    last_quantile_levels: list[float] | None # length Q, strictly increasing, contains 0.5
    def validate_environment(self) -> dict[str, Any]
    def load(self) -> "<Name>Provider"
    def predict(self, history: pd.DataFrame) -> np.ndarray   # shape (P,), float, finite; = 0.5 quantile
    def inspect_properties(self) -> dict[str, Any]
```
P = number of positions in the provider's history contract (7 for the existing n1..n7 contract used by
Chronos-2 and spec 006). Q = len(QUANTILE_LEVELS).

| Condition | Pre / post | Error status |
|---|---|---|
| revision not 40 lowercase hex | pre (load) | INVALID_REQUEST |
| env python missing | pre (validate_environment) | DEPENDENCY_MISSING |
| runner script missing | pre (validate_environment) | PROVIDER_NOT_IMPLEMENTED |
| history lacks a position column or draw_date | pre (predict, before runner) | INVALID_REQUEST |
| NaN in a position column | pre (predict, before runner) | INVALID_REQUEST |
| runner wrote no response | post | PROVIDER_EXECUTION_FAILED (message contains `rc=<n>`) |
| runner status ≠ OK | post | runner's status, runner's message |
| quantiles wrong shape / non-finite / decreasing | post | INVALID_OUTPUT |

Constants that runner and provider must share: MODEL_ID, REPO_ID, REVISION, QUANTILE_LEVELS,
FIXED_SEED = 42, FIXED_PREDICTION_LENGTH = 1, FIXED_CONTEXT_LENGTH, FIXED_BATCH_SIZE.
Standard quantile grid for new providers: `[0.01, 0.05, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 0.95, 0.99]`
unless the model cannot produce it (then the spec states the grid and the PMF layer handles it).

## 2. Runner contract (isolated environment)

```python
def default_pipeline_factory(snapshot_path: str, device: str) -> Any   # imports torch / model lib inside
def run_provider(request: dict[str, Any], pipeline_factory: Callable[[str, str], Any] | None = None) -> dict[str, Any]
def main(argv: list[str] | None = None) -> int   # --request PATH --response PATH; always writes JSON; returns 0
```
Validation order: identity (model_id, repo_id, revision) → local_files_only → fixed parameters →
snapshot files and pinned hashes → pipeline. The factory is never called when validation fails.
No torch / model-library import at module top level (unit tests run in the main env).

## 3. Runner JSON (schema_version 1)

Request:
```json
{"schema_version": 1, "model_id": "str", "repo_id": "str", "revision": "40-hex",
 "snapshot_path": "str", "local_files_only": true, "device": "cuda|cpu", "dtype": "float32",
 "seed": 42, "prediction_length": 1, "batch_size": 7, "context_length": 2048,
 "quantile_levels": [0.01, "..."], "history": [{"n1": 1, "...": 0, "draw_date": "YYYY-MM-DD"}]}
```
Response OK:
```json
{"schema_version": 1, "status": "OK", "model_id": "str", "repo_id": "str", "revision": "40-hex",
 "snapshot_path": "str", "predictions": [0.0], "quantiles": [[0.0]], "quantile_levels": [0.0],
 "device": "str", "peak_vram_bytes": 0,
 "properties": {"weight_path": "str", "weight_sha256": "64-hex", "config_sha256": "64-hex"}}
```
Response error: `{"schema_version": 1, "status": "<STATUS>", "message": "str"}`.
Machine-checkable JSON Schema files are proposed in gap-audit G-2 (spec 014).

## 4. PMF layer contract (spec 011)

```python
def quantiles_to_pmf(quantiles: np.ndarray, levels: Sequence[float], support: np.ndarray) -> np.ndarray
    # quantiles (P, Q) -> pmf (P, K); K = len(support); rows >= 0 and sum to 1 (atol 1e-9)
def probs_to_pmf(probs: np.ndarray, classes: np.ndarray, support: np.ndarray) -> np.ndarray
    # classifier output (P, C) -> pmf (P, K); classes outside support get 0
def hit_pm1_point(pmf: np.ndarray, support: np.ndarray) -> np.ndarray
    # (P, K) -> (P,) integers in support maximising p[k-1] + p[k] + p[k+1]; ties -> smaller k
```
Properties tested with Hypothesis (gap-audit G-3): every value non-negative, each row sums to 1,
no mass outside the support, CDF non-decreasing, point forecast inside the support.

## 5. RAF gate contract (spec 012)

```python
@dataclass(frozen=True)
class RafDecision:
    fold_id: str
    use_retrieval: bool
    score_with: float       # inner-validation Hit@±1 with retrieval
    score_without: float
    margin: float           # required improvement; default 0.0 (strictly greater)
def decide_retrieval(fold_id: str, score_with: float, score_without: float, margin: float = 0.0) -> RafDecision
```
Retrieval index is built from training folds only (no outer-test rows). Decision is recorded in the ledger.

## 6. Negative controls contract (spec 013)

```python
def time_shuffled(history: pd.DataFrame, seed: int) -> pd.DataFrame     # permutes rows, keeps columns, resets draw_date order
def uniform_random(history: pd.DataFrame, game: str, seed: int) -> pd.DataFrame  # legal draws for the game, same length
```
Acceptance rule (requirements §4): a model is REJECTED when either control shows a Hit@±1 gain over
the baseline that is significant after Holm correction, or when its gain on real data is not significant
after Holm correction.

## 7. Evidence ledger line
See `ledger-schema.md`.
