#!/usr/bin/env bash
# CPU-only local verification of the shared lease foundation (Issue #413).
set -Eeuo pipefail
umask 077
if [[ $# != 2 ]]; then
    echo 'usage: bash scripts/harness/verify_shared_gpu_lease.sh EXPECTED_SHA ABSOLUTE_PYTHON' >&2
    exit 2
fi
EXPECTED=$1
PY=$2
[[ "$EXPECTED" =~ ^[0-9a-f]{40}$ && "$PY" = /* && -x "$PY" ]]
ROOT=$(git rev-parse --show-toplevel)
cd "$ROOT"
[[ $(git rev-parse HEAD) == "$EXPECTED" ]]
[[ -z $(git status --porcelain --untracked-files=normal) ]]
OUT=$(mktemp -d "${TMPDIR:-/tmp}/loto-shared-lease-XXXXXXXX")
[[ "$OUT" != "$ROOT"/* ]]
finish() {
    rc=$?
    printf '%s\n' "$rc" > "$OUT/exitcode.txt"
    (cd "$OUT" && sha256sum *.log *.exit head.txt exitcode.txt > SHA256SUMS) || true
    printf '\nRUN_DIR=%s\nEXIT_CODE=%s\n' "$OUT" "$rc"
}
trap finish EXIT
printf '%s\n' "$EXPECTED" > "$OUT/head.txt"
export PYTHONPATH="$ROOT/src"
export PYTHONDONTWRITEBYTECODE=1
export CUDA_VISIBLE_DEVICES=""
export XDG_STATE_HOME="$OUT/state"
export OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
export RUFF_CACHE_DIR="$OUT/ruff-cache"
mkdir -p "$XDG_STATE_HOME"
SOURCES=(
    src/loto/harness/resources/admission.py
    src/loto/harness/resources/delegation.py
    src/loto/gpu_exclusive/supervisor.py
    src/loto/gpu_exclusive/adapters.py
    src/loto/harness/resources/leases.py
    src/loto/harness/resources/scheduler.py
    src/loto/probabilistic/resources.py
    src/loto/probabilistic/runner.py
    src/loto/orchestration/resource_scheduler_impl.py
    src/loto/orchestration/weighted_resource_scheduler.py
    src/loto/orchestration/resource_aware_broad_campaign_impl.py
    src/loto/orchestration/process_observer.py
    scripts/run_weighted_resource_aware_broad_campaign.py
)
TESTS=(
    tests/harness/test_resources.py
    tests/harness/test_lease_identity.py
    tests/harness/test_shared_admission.py
    tests/harness/test_gpu_lease_delegation.py
    tests/harness/test_gpu_handoff_marker.py
    tests/gpu_exclusive/test_shared_supervisor_lease.py
    tests/gpu_exclusive/test_supervisor.py
    tests/gpu_exclusive/test_nvidia_probe_safety.py
    tests/harness/test_admission_order.py
    tests/harness/test_probabilistic_shared_lease.py
    tests/probabilistic/test_resource_dispatcher.py
    tests/test_resource_scheduler_planning.py
    tests/test_scheduler_stabilization_271.py
    tests/test_weighted_resource_scheduler.py
    tests/test_resource_aware_broad_campaign.py
    tests/test_weighted_runtime_observation.py
    tests/test_live_process_sampler.py
    tests/test_gpu_capacity_contract.py
    tests/test_weighted_capacity_contract.py
    tests/test_broad_gpu_capacity_integration.py
)
for path in "${SOURCES[@]}" "${TESTS[@]}"; do
    git ls-files --error-unmatch "$path" >/dev/null
    [[ $(git hash-object "$path") == $(git rev-parse "HEAD:$path") ]]
done
FAILED=0
run() {
    local name=$1 rc=0
    shift
    printf '\n=== %s ===\n' "$name"
    timeout --kill-after=15s 1200s "$@" > "$OUT/$name.log" 2>&1 || rc=$?
    printf '%s\n' "$rc" > "$OUT/$name.exit"
    printf '%s EXIT_CODE=%s\n' "$name" "$rc"
    if (( rc != 0 )); then FAILED=1; fi
}
run ruff "$PY" -m ruff check "${SOURCES[@]}" "${TESTS[@]}"
run format "$PY" -m ruff format --check "${SOURCES[@]}" "${TESTS[@]}"
run mypy "$PY" -m mypy --cache-dir "$OUT/mypy-cache" "${SOURCES[@]}"
run pytest "$PY" -m pytest -q -rs -p no:cacheprovider --basetemp "$OUT/pytest-tmp" "${TESTS[@]}"
[[ $(git rev-parse HEAD) == "$EXPECTED" ]]
[[ -z $(git status --porcelain --untracked-files=normal) ]]
exit "$FAILED"
