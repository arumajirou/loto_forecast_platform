# Requirements
- Existing V14 worktree and overlay interpreter at the paths in launch.sh; V14 full source identity, completed benchmark inventory and frozen five-game snapshot must match.
- Linux systemd user manager, cgroup v2, nvidia-smi, flock, sha256sum, existing Python packages (no installation).
- One GPU, at least 12,000 MiB initially free, no foreign CUDA compute processes; original router inactive and gate idle.
- Four or more allowed logical CPUs; two per case, up to sixteen. Available RAM >=12 GiB before scheduling; systemd MemoryMax=64G, TasksMax=4096.
- Old campaign must be inactive or explicitly switched. Preserve existing data, artifacts and registries.
