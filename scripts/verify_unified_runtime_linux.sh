#!/usr/bin/env bash
# Targeted CPU-only verification for PR 440; no install, push, DB or GPU operations.
set -Eeuo pipefail
umask 077
export LC_ALL=C
export GIT_TERMINAL_PROMPT=0
[[ "$(uname -s)" == Linux ]] || { echo "BLOCKED: Linux required"; exit 2; }
[[ $# == 2 && "$1" =~ ^[0-9a-f]{40}$ && "$2" == /* ]] || { echo "usage: bash $0 EXPECTED_HEAD ABSOLUTE_VENV_PYTHON"; exit 2; }
EXPECTED="$1"
ROOT="$(git rev-parse --show-toplevel)"
[[ "$(git -C "$ROOT" rev-parse HEAD)" == "$EXPECTED" ]] || { echo "BLOCKED: HEAD mismatch"; exit 2; }
[[ "$(git -C "$ROOT" branch --show-current)" == feat/unified-forecast-runtime ]] || { echo "BLOCKED: wrong branch"; exit 2; }
[[ -z "$(git -C "$ROOT" status --porcelain)" ]] || { echo "BLOCKED: dirty checkout"; exit 2; }
[[ "$(git -C "$ROOT" remote get-url origin)" =~ ^(https://github\.com/|git@github\.com:)arumajirou/loto_forecast_platform(\.git)?$ ]] || { echo "BLOCKED: origin mismatch"; exit 2; }
PY="$2"
[[ -x "$PY" && -f "$(dirname "$PY")/../pyvenv.cfg" ]] || { echo "BLOCKED: existing virtual environment required"; exit 2; }
STATE="${XDG_STATE_HOME:-$HOME/.local/state}/loto-runtime-verification"
mkdir -p "$STATE"
exec 9>>"$STATE/verify.lock"
if flock -n -E 75 9; then
    echo "LOCK_STATUS=ACQUIRED"
else
    lock_rc=$?
    printf 'LOCK_PATH=%s\n' "$STATE/verify.lock"
    if (( lock_rc == 75 )); then
        echo "BLOCKED: verification already active"
        echo "LOCK_STATUS=BUSY"
        if command -v fuser >/dev/null 2>&1; then
            # Read-only: these are candidate holders, not permission to kill them.
            fuser -v -- "$STATE/verify.lock" 9>&- || true
        fi
    else
        echo "BLOCKED: lock acquisition failed (exit $lock_rc)"
        echo "LOCK_STATUS=ERROR"
    fi
    exit 2
fi
OUT="$(mktemp -d "$STATE/run-XXXXXXXX")"
WT="$OUT/worktree"
mkdir "$OUT/results"
finish() {
    rc=$?
    trap - EXIT
    set +e
    if [[ -d "$WT" ]]; then
        cd "$ROOT"
        git -C "$ROOT" worktree remove "$WT" 9>&- >>"$OUT/results/cleanup.log" 2>&1
        cleanup=$?
        printf '%s\n' "$cleanup" >"$OUT/results/cleanup.exit"
        if (( cleanup != 0 )); then rc=1; fi
    fi
    printf '%s\n' "$rc" >"$OUT/results/exitcode.txt"
    (cd "$OUT/results" && find . -maxdepth 1 -type f ! -name SHA256SUMS -print0 | sort -z | xargs -0 sha256sum > SHA256SUMS) 9>&-
    printf 'EXIT_CODE=%s\nEVIDENCE=%s\n' "$rc" "$OUT/results"
    exit "$rc"
}
trap finish EXIT
git -C "$ROOT" worktree add --detach "$WT" "$EXPECTED" 9>&-
cd "$WT"
[[ "$(git rev-parse HEAD 9>&-)" == "$EXPECTED" ]]
export CUDA_VISIBLE_DEVICES=""
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1 NUMEXPR_NUM_THREADS=1
export PYTHONDONTWRITEBYTECODE=1 PYTHONNOUSERSITE=1
export PYTHONPATH="$WT/src"
export COVERAGE_FILE="$OUT/results/.coverage"
export MPLCONFIGDIR="$OUT/matplotlib"
export XDG_CACHE_HOME="$OUT/cache"
unset PYTHONOPTIMIZE
printf '%s\n' "$EXPECTED" >"$OUT/results/head.txt"
printf '%s\n' "NOT_RUN: GPU, DB, full suite, formal acceptance, independent judge" >"$OUT/results/scope.txt"
"$PY" --version 9>&- >"$OUT/results/python.txt" 2>&1
"$PY" -c 'import pathlib, loto; p = pathlib.Path(loto.__file__).resolve(); print(p); assert p.is_relative_to(pathlib.Path.cwd() / "src")' 9>&- >"$OUT/results/import-origin.txt" 2>&1
mapfile -t SOURCES < <(git ls-files 'src/loto/evaluation/runtime_*.py' 'src/loto/evaluation/prediction_seal.py' 9>&-)
mapfile -t TESTS < <(git ls-files 'tests/evaluation/test_runtime_*.py' 'tests/evaluation/test_prediction_seal.py' 9>&-)
(( ${#SOURCES[@]} > 0 && ${#TESTS[@]} > 0 ))
printf '%s\n' "${SOURCES[@]}" "${TESTS[@]}" >"$OUT/results/paths.txt"
failed=0
run() {
    local name="$1" seconds="$2" rc=0
    shift 2
    echo "=== $name ==="
    # The controller owns fd 9; test workers must never inherit its flock.
    timeout --kill-after=15s "${seconds}s" "$@" 9>&- >"$OUT/results/$name.log" 2>&1 || rc=$?
    printf '%s\n' "$rc" >"$OUT/results/$name.exit"
    echo "$name EXIT=$rc"
    if (( rc != 0 )); then failed=1; fi
}
run ruff 120 "$PY" -m ruff check --no-cache "${SOURCES[@]}" "${TESTS[@]}"
run format 120 "$PY" -m ruff format --check --no-cache "${SOURCES[@]}" "${TESTS[@]}"
run mypy 300 "$PY" -m mypy --cache-dir "$OUT/mypy-cache" "${SOURCES[@]}"
run pytest 1800 "$PY" -m pytest -p no:cacheprovider -ra "${TESTS[@]}" --junitxml="$OUT/results/pytest.xml" --cov=loto.evaluation --cov-report="xml:$OUT/results/coverage.xml"
git status --porcelain 9>&- >"$OUT/results/worktree-status.txt"
[[ ! -s "$OUT/results/worktree-status.txt" ]] || failed=1
# Exit 0 only means these commands exited 0; skipped tests remain skipped.
exit "$failed"
