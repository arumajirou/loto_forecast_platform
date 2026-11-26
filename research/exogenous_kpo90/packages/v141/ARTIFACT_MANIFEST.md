# Artifact manifest
- prepare.py: verify exact V14 base and create isolated copy, retain snapshot and historical benchmark.
- controller.py, policy.py, worker.py: scheduler, admission, worker and reporting.
- common.py: V14 case definitions and evidence reuse verifier.
- before/, new/: exact old and modified three Python modules (nf_gpu_guard, nf_managed_runs, nf_managed_child).
- v14-manifest.json: expected V14 source identities.
- launch.sh: systemd launcher with explicit optional old-service switch.
- test_parallel.py: focused tests, verification.log: execution record.
- README, design, verification and handoff Markdown; SHA256SUMS: package content checks.
