# Risk register — 005

| ID | Risk | Impact | Mitigation | Owner |
|---|---|---|---|---|
| R1 | Peak VRAM of a model exceeds 14 GB | Model cannot be certified | Use the next smaller variant; record measured VRAM in the smoke run | Claude |
| R2 | Research-only license misuse in public outputs | License breach | NFR-03 path allowlist; no weights or raw predictions in public PRs | Claude / reviewer |
| R3 | Local LLM edits tests to pass | False success | Test SHA-256 in tasks.yaml checked by reviewer (Q33) | Reviewer |
| R4 | Local LLM and forecast model contend for GPU | OOM, invalid runtime evidence | NFR-07 unload step before GPU runs | Claude |
| R5 | Apparent gains from chance with many models | False discovery | Holm correction over the cycle family; negative controls | Judge |
| R6 | Draws are fair and independent | No model beats the baseline | Treated as a valid result (`NO_MODEL_BEATS_BASELINE`) | — |
| R7 | Timestral is installed from GitHub, not PyPI | The source can move or disappear | Resolved 2026-12-28: commit, revision, hashes and licence pinned in spec 008 | Claude |
| R8 | Upstream library pins conflict (torch, transformers) | Environment build fails | One isolated environment per model (NFR-05) | Claude |
