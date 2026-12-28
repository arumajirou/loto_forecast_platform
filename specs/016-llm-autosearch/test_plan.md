# 016 LLM autosearch: test plan

| Level | Where | Needs | Covers |
|---|---|---|---|
| Unit | `tests/autosearch/`, one file per card T-5052 to T-5059 | CPU, synthetic draws, fake clock, a fake server on 127.0.0.1 | REQ-001 to REQ-019 |
| Acceptance | T-1601 to T-1605 in `tasks.yaml` | CPU with at most 8 processes; T-1604 and T-1605 also need the local model server | ACC-01 to ACC-06 |

Tests written by the RED author must contain the test names in `trace.csv`. No test uses real draws, the GPU, the network
outside loopback, Holdout or Prospective data. Passing unit tests with a fake LLM says nothing about ACC-04 and ACC-05.
