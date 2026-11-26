#!/usr/bin/env bash
set -Eeuo pipefail
umask 077
exec 8>&- 9>&-
PKG="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
BASE=/mnt/e/env/tools
OLD="$BASE/nf-v132-v14-campaign"
ROOT="$BASE/nf-v141-parallel-campaign"
PY="$BASE/nf-v131-xlstm-20261126-004525-940492/.venv/bin/python"
SWITCH=0
if [[ "${1:-}" == --switch ]]; then SWITCH=1; shift; fi
PROFILE="${1:-formal}"; HOURS="${2:-12}"; MAX="${3:-8}"; CASE_TIMEOUT="${4:-14400}"
[[ "$PROFILE" == pilot || "$PROFILE" == formal ]]
[[ "$HOURS" =~ ^[0-9]+$ && "$MAX" =~ ^[0-9]+$ && "$CASE_TIMEOUT" =~ ^[0-9]+$ ]]
(( HOURS>=1 && HOURS<=72 && MAX>=2 && MAX<=8 && CASE_TIMEOUT>=600 && CASE_TIMEOUT<=86400 ))
cd "$BASE"
RID="$(date +%Y%m%d-%H%M%S)-$$"; OUT="$ROOT/attempts/$RID"
mkdir -p "$OUT"
finish(){ RC=$?; echo "$RC" > "$OUT/launcher-exitcode.txt"; echo "LAUNCHER_EXIT_CODE=$RC OUT=$OUT"; read -r -p 'Enterで終了...' </dev/tty || true; }
trap finish EXIT
exec > >(tee "$OUT/launcher.log") 2>&1
unset BASH_ENV ENV PYTHONOPTIMIZE PYTHONSTARTUP PYTHONHOME LOTO_NF_PARALLEL_OWNER
export PYTHONDONTWRITEBYTECODE=1 PYTHONNOUSERSITE=1
(cd "$PKG" && sha256sum -c --quiet SHA256SUMS)
test -x "$PY"
"$PY" - "$PKG" <<'PYTHON'
import pathlib,sys
for p in pathlib.Path(sys.argv[1]).rglob('*.py'):compile(p.read_bytes(),str(p),'exec')
print('PACKAGE_SYNTAX=PASS')
PYTHON
# Install into a private source copy. Never patch the old live source.
# Release the setup lock before systemd-run; do not leak descriptor to the service.
(
    flock -n 7
    "$PY" "$PKG/prepare.py" "$ROOT"
) 7>"$ROOT/setup.lock"
# Existing parallel service must not be duplicated.
for FILE in "$ROOT"/attempts/*/unit.txt; do
    [[ -f "$FILE" ]] || continue
    U="$(cat "$FILE")"
    STATE="$(systemctl --user show "$U" -p ActiveState --value)"
    [[ "$STATE" == inactive || "$STATE" == failed ]] || { echo "BLOCKED_EXISTING_PARALLEL_UNIT=$U $STATE"; exit 2; }
done
# User-local preflight tests in the isolated copy. No extra installation.
(cd "$ROOT/work" && CUDA_VISIBLE_DEVICES='' PYTHONPATH="$ROOT/work/src:$PKG" "$PY" -m pytest -q "$PKG/test_parallel.py" tests/test_nf_v132.py) > "$OUT/preflight.log" 2>&1
cat "$OUT/preflight.log"
# Stop only the explicitly identified old campaign when the operator passed --switch.
# Preserve all its files, SQLite rows, and interrupted case evidence.
for FILE in "$OLD"/attempts/*/unit.txt; do
    [[ -f "$FILE" ]] || continue
    U="$(cat "$FILE")"
    STATE="$(systemctl --user show "$U" -p ActiveState --value)"
    if [[ "$STATE" == inactive || "$STATE" == failed ]]; then continue; fi
    if [[ "$SWITCH" != 1 || "$U" != nf-v132-v14-20261126-012048-1068032 ]]; then
        echo "BLOCKED_OLD_CAMPAIGN=$U $STATE"; exit 2
    fi
    echo "OPERATOR_AUTHORIZED_STOP=$U"
    systemctl --user stop "$U"
    STATE="$(systemctl --user show "$U" -p ActiveState --value)"
    [[ "$STATE" == inactive || "$STATE" == failed ]] || { echo 'OLD_SERVICE_NOT_STOPPED'; exit 2; }
done
# The source campaign lock and both GPU/development locks are held again by the new controller.
STATE="$(systemctl --user is-active llama-swap-hermes.service || true)"
[[ "$STATE" == inactive || "$STATE" == failed ]] || { echo 'BLOCKED_LLM_ROUTER_NOT_STOPPED'; exit 2; }
nvidia-smi
PIDS="$(nvidia-smi --query-compute-apps=pid --format=csv,noheader,nounits)"
[[ -z "$PIDS" ]] || { echo 'BLOCKED_GPU_BUSY'; exit 2; }
UNIT="nf-v141-parallel-$RID"
printf '%s\n' "$UNIT" > "$OUT/unit.txt"
args=(--user --unit="$UNIT" --property="WorkingDirectory=$ROOT/work" --property="RuntimeMaxSec=$((HOURS*3600+900))" --property=KillMode=control-group --property=MemoryMax=64G --property=TasksMax=4096 --property="StandardOutput=append:$OUT/run.log" --property="StandardError=append:$OUT/run.log" --setenv="PATH=$(dirname "$PY"):$PATH" --setenv="PYTHONPATH=$ROOT/work/src" --setenv=CUDA_VISIBLE_DEVICES=0 --setenv=LOTO_NF_GPU_ENABLE=1 --setenv=PYTHONDONTWRITEBYTECODE=1 --setenv=PYTHONNOUSERSITE=1 --setenv=OMP_NUM_THREADS=1 --setenv=OPENBLAS_NUM_THREADS=1 --setenv=MKL_NUM_THREADS=1 --setenv=NUMEXPR_NUM_THREADS=1)
systemd-run "${args[@]}" "$PY" -u "$PKG/controller.py" --root "$ROOT" --attempt "$OUT" --profile "$PROFILE" --hours "$HOURS" --max-parallel "$MAX" --case-timeout "$CASE_TIMEOUT"
echo "UNIT=$UNIT OUT=$OUT"
sleep 3
tail -25 "$OUT/run.log" || true
