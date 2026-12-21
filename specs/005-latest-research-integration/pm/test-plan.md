# Program 005 — test plan (テスト計画書)

Status: PROPOSED. Evaluation protocol (unchanged except the Q48 metric wording): `docs/EVALUATION_PROTOCOL.md`.
Per-spec plans: `specs/NNN-*/test_plan.md`.

## 1. Test levels

| Level | What | Needs | Gate | Runs where |
|---|---|---|---|---|
| L1 unit (contract) | provider/runner/PMF/RAF/controls contracts | none (fakes) | PR (pytest baseline gate) | main env |
| L2 property | Hypothesis properties for PMF, decoding, quantiles | none | PR | main env |
| L3 regression | existing suites (e.g. Chronos runtime audits) unchanged | as today | PR | main env |
| L4 runtime certification | load, inference, shape, finite, device, unload, peak VRAM | GPU, cached weights | G1 | isolated env via GPU supervisor |
| L5 evaluation | rolling CV, holdout 50, OOF, six games | GPU/CPU | G2 | evaluation campaign |
| L6 negative controls | time-shuffled + uniform-random | as L5 | G1 (run), G2 (decision) | evaluation campaign |
| L7 mutation (proposal G-4) | mutmut on new modules | CPU | none (report only) | manual / nightly |

## 2. Statistics
- Primary: Hit@±1. Secondary always reported: Hits@7, calibration non-inferiority, MAE, MSE, RMSE, CRPS, PMF log loss.
- Multiple comparisons: Holm; family = all models × games × metrics in one research cycle.
- Seeds: model seed fixed to 42 inside runners; evaluation repeats use the protocol's seed list.
- Prediction hash recorded before outcomes are read (existing prospective lock).

## 3. Test integrity rules
- Tests are written by Claude before implementation; their SHA-256 is recorded in `tasks.yaml`.
- The implementer never edits tests. The reviewer recomputes the hash; a mismatch makes the task FAILED.
- A test that passes before implementation is a defective test and is rewritten (RED must be observed).
- A scratch reference implementation may be used to prove the tests are satisfiable; it is discarded,
  never committed (done for spec 006: 39/39 passed, then removed).

## 4. Data for tests
- Unit/property: synthetic fixtures only (e.g. 520 draws, integers in range, seed 7). No real draw data in tests.
- Evaluation: canonical history through existing loaders; holdout and prospective sets are never used for selection.

## 5. Entry / exit criteria per spec
- Entry: requirements confirmed by the owner, design written, task cards split.
- Exit: all REQ tests pass, L3 unchanged, L4 recorded (if a model), Judge result in ledger → VERIFIED.
