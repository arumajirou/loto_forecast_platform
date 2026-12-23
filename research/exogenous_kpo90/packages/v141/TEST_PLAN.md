# Test plan
1. Package SHA-256 and all Python/Bash syntax checks.
2. Local focused tests: scheduler admission and RAM/VRAM policy, compute inventory, unauthorized shared lease rejection, lock ownership simulation, separate actual CPU process launch with mocked GPU telemetry, V14 CUDA proof and lock regression tests.
3. On user machine: original source identity/snapshot integrity, focused regression gate before switch, actual GPU overlap and complete pilot matrix with original independent evidence audit. Review gpu-samples.jsonl, batches.jsonl, worker logs and registry results.
4. Formal matrix after pilot. Compare Hit@±1, MAE, MSE, RMSE, position and all-position Hit@±1 and baselines; check seed mean/variance/worst. Compare elapsed/batch throughput with V14 only under comparable conditions; CPU allocations differ. Final full repo quality and CI are NOT_RUN in this package, requiring separate integration once actual parallel runtime verified.
