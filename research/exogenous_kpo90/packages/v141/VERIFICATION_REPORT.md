# Verification report
PARTIALLY_VERIFIED.
- Container: V14 package SHA256SUMS verified; V14 source files inspected directly. Isolated source overlay created, Python and bash syntax PASS. Focused pytest 17 passed (includes actual CPU subprocesses with simulated GPU telemetry and prior V14 regression tests). See verification.log.
- No NVIDIA GPU or user systemd/PostgreSQL access in this container. Actual parallel GPU training, Ray cluster coexistence, OOM recovery under real load, performance improvements, original worktree deployment, full pytest/Ruff/mypy/dependency scan, CI and production integration are NOT_RUN.
- GPU context overlap is evidence of concurrent allocated contexts, not simultaneous kernel throughput. Sampled peaks may miss short allocations. Initial memory estimate is not a hard quota.
- Prior V14 successful cases are preserved but not counted as V14.1 certification; parallel pilot is repeated on frozen snapshot. No Git commit/push or production DB write.
