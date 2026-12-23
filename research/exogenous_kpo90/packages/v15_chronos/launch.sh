#!/usr/bin/env bash
set -Eeuo pipefail
umask 077
cd "$(dirname "$(realpath "$0")")"
PKG="$PWD"
ROOT=/mnt/e/env/tools/nf-v141-parallel-campaign/snapshot
OUT="${V15_OUT:-/mnt/e/env/tools/v15-chronos-$(date +%Y%m%d-%H%M%S)-$$}"
mkdir -p "$OUT"
exec > >(tee -a "$OUT/launcher.log") 2>&1
finish(){ rc=$?; echo "$rc" > "$OUT/launcher-exitcode.txt"; echo "OUT=$OUT EXIT_CODE=$rc"; }
trap finish EXIT
sha256sum -c SHA256SUMS
(cd "$ROOT"; sha256sum -c SHA256SUMS)
PY="${V15_PYTHON:-}"
if [[ -z "$PY" ]]; then
  for p in /mnt/e/env/tools/nf-v131-xlstm-20261126-004525-940492/.venv/bin/python /mnt/e/env/ts/loto_forecast_platform/.venv/bin/python "$PKG/.venv/bin/python"; do
    if [[ -x "$p" ]] && CUDA_VISIBLE_DEVICES='' "$p" -c 'import numpy,pyarrow; from chronos import ChronosPipeline,ChronosBoltPipeline,Chronos2Pipeline' >/dev/null 2>&1; then PY="$p"; break; fi
  done
fi
[[ -n "$PY" && -x "$PY" ]] || { echo 'BLOCKED: set V15_PYTHON to existing compatible environment'; exit 2; }
CUDA_VISIBLE_DEVICES='' "$PY" -c 'import numpy,pyarrow; from chronos import ChronosPipeline,ChronosBoltPipeline,Chronos2Pipeline'
MODE="${1:-cpu}"; shift || true
[[ "$MODE" == cpu || "$MODE" == cuda ]] || exit 2
UNIT="v15-chronos-$(date +%Y%m%d-%H%M%S)-$$"
# CPU runs are also isolated and bounded; GPU admission is performed inside worker.
systemd-run --user --unit="$UNIT" --property=RuntimeMaxSec=7200 --property=MemoryMax=24G --property=TasksMax=256 --property=KillMode=control-group --property=CPUQuota=400% --property="WorkingDirectory=$PKG" --setenv="PYTHONPATH=$PKG/src" --setenv=PYTHONDONTWRITEBYTECODE=1 --setenv=OMP_NUM_THREADS=1 --setenv=OPENBLAS_NUM_THREADS=1 --setenv=MKL_NUM_THREADS=1 --expand-environment=no /bin/bash "$PKG/worker_wrapper.sh" "$OUT" "$PY" -m v15.run --catalog "$PKG/catalog.csv" --snapshot "$ROOT" --out "$OUT" --device "$MODE" "$@"
echo "$UNIT.service" > "$OUT/unit.txt"
echo "UNIT=$UNIT.service OUT=$OUT"
