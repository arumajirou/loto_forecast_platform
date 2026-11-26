# TEST_PLAN

See README.md and VERIFICATION_REPORT.md for scope, run procedure and limitations.
Local unit tests: causal slice, batch invariance with mock extractor, pooling, invalid context, holdout exclusion. Target pilot: real model load, shape, finite values, batch/single and reversed-order equality, Parquet integrity, repeat-run and resume, then GPU process/VRAM checks. No formal holdout scoring.
