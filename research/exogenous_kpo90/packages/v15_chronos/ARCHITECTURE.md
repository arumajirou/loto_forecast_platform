# ARCHITECTURE

See README.md and VERIFICATION_REPORT.md for scope, run procedure and limitations.
Catalog -> fixed revision adapter -> causal windows -> pooled vectors -> immutable per-run plan -> atomic Parquet shards and checksum sidecars. GPU guard uses existing nf-supervisor-development.lock and nf-v13-gpu.lock, refuses active LLM router or compute process at admission. systemd limits process group, memory, tasks, CPU, and time.
