# V14.1 — bounded parallel GPU cases

Status: PARTIALLY_VERIFIED. Source implementation and local CPU/mocked telemetry tests completed. Actual CUDA concurrency, Ray multi-cluster operation, and speedup on RTX 5070 Ti are not yet verified.

Launch after extraction with `bash launch.sh --switch formal 12 8 14400`. `--switch` explicitly authorizes stopping only `nf-v132-v14-20261126-012048-1068032`; an in-flight case may be interrupted. Use `bash launch.sh formal 12 8 14400` to refuse any active old service and resume a prior V14.1 attempt. Old artifacts remain untouched. The new campaign uses the exact verified V14 snapshot and a separate source copy, not an in-place patch. No LLM, Git writes, dependency installs, DB writes, or production service changes.

Initial two independent GPU cases, maximum eight subject to CPU/VRAM/RAM checks. This is case-level parallelism, NOT concurrent trials within a case. Preserve existing HPO search order, seed, per-position modeling, rolling evaluation, model parameters and formal test budget. CPU allocation changes to two exclusive affinity cores per case, up to sixteen. Pilot ten cases must succeed and successful cross-case CUDA-context overlap must be observed before formal. Historical V14 results are not re-certified automatically.
