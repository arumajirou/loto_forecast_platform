# Verification Report

Evidence timestamp: 2026-11-26 21:22 JST

## V14.1

Status: FAILED

- Started: 02:05:26 JST
- Exited: 10:25:36 JST
- Exit status: 1
- Result: exit-code
- Runtime: 8h 20m 10s
- Root exception: unconfirmed

## V15.1 Chronos

Status: PARTIALLY_VERIFIED

- Generation process exit code: 0
- Model directories: 11
- Parquet files: 6281
- Storage: approximately 2.5 GB
- Candidate embedding dimensions: 6144
- Full causality certification: pending

## V16.3

Status: EXECUTED / RUNNING at evidence timestamp

- Feature candidates: 6111
- Feature groups: 37
- Completed trials: 172
- Completed cases: 1
- Numbers3 N1 base outer evaluation:
  - N: 60
  - Hit@±1: 28.333333%
  - MAE: 2.866667
  - MSE: 12.3
- Highest observed inner validation: 46.666667%
- Causality: UNVERIFIED
- Holdout: not scored

## Bingo5

- Existing Hybrid features: 1847 candidates
- Existing rows: 3064
- Series: 8
- Rows per series: 383
- Date range: 2018-07-04 to 2025-11-26
- Latest data integration: pending
- Historical 64.13% result: reproduction pending
- Theoretical optimal Hit@±1 baseline: 60%

## Conclusion

No scientifically certified 90% result exists.

Values above are derived from operator-provided logs.
They are not a fresh reproduction of model training.
