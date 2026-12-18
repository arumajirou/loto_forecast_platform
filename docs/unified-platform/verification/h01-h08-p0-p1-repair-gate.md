# H01–H08 P0/P1 repair gate (Issue #447)

Status: BLOCKED pending candidate integration and local revalidation. This document is a remediation checkpoint, not a code fix or acceptance.

Baseline: cfdc82ca37a36d9d192841efe563e73a7cbcbd9a
Candidate patch SHA256: 4f928f5aa3f96727383d60accb6d26410d27e8c79e1d1c7bd547875687889da9
Candidate manifest SHA256: 278670b94fde1d63aede87bd3777c38bc10bdfb53b7f71f333dad8834af2c632

## Blocking implementation changes

1. **P0 rollback** (`src/loto/harness/loop/workspace.py`): remove the fallback `git restore --staged --worktree --source=HEAD -- .`. It overwrites unrelated tracked changes and does not restore checkpoint patches. Fail closed on mismatch unless an exact, validated, conflict-free restore is implemented. Test that unrelated staged/unstaged edits survive failed rollback and that mismatched HEAD is rejected.
2. **P1 report writing** (`src/loto/harness/cli.py`): replace check-then-`write_text` with safe temporary files in the target directory, fsync, atomic replacement, no-follow handling and explicit partial-pair failure semantics. Test symlink swap and interrupted write.
3. **P1 shared leases** (`src/loto/harness/loop/scheduler.py`): fail closed for GPU/writer tasks when no shared lease root is configured, rather than silently using process-local scheduling only. Test independent scheduler processes racing for GPU and writer.

## Gate

Integrate the entire verified 16-file candidate first, preserving its exact scope and hashes; do not silently substitute main versions. Re-run focused regressions, full harness pytest, Ruff, format, mypy and actual Gitleaks in an isolated local worktree. Review pre-existing 11 gateway.yaml findings separately; classify public/private delivery based on the actual diff. Issue a new candidate manifest and independent judge verdict. No main changes, merge, force-push or Actions trigger. Record commit SHA and remote readback after authorized delivery.
