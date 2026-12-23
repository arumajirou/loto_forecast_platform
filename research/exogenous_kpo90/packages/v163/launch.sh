#!/usr/bin/env bash
set -Eeuo pipefail
umask 077
PKG="$(cd -- "$(dirname -- "$0")" && pwd)"
BASE=/mnt/e/env/tools
PY="$BASE/nf-v131-xlstm-20261126-004525-940492/.venv/bin/python"
SNAP="$BASE/nf-v141-parallel-campaign/snapshot"
FORMAL="$BASE/v15-chronos-formal-20261126-024258-657500"
(cd "$PKG"; sha256sum -c SHA256SUMS)
(cd "$SNAP"; sha256sum -c SHA256SUMS)
export PYTHONPATH="$PKG/src" CUDA_VISIBLE_DEVICES='' OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1 PYTHONDONTWRITEBYTECODE=1
"$PY" -c 'import pyarrow, pandas, optuna, sklearn'
"$PY" -m pytest -q -p no:cacheprovider "$PKG/tests"
ACTIVE=$(systemctl --user list-units 'v163-*.service' --state=active,activating,deactivating --no-legend --plain)
[[ -z "$ACTIVE" ]] || { echo BLOCKED_EXISTING_V163; exit 3; }
RID="$(date +%Y%m%d-%H%M%S)-$$"
OUT="$BASE/v163-explore-$RID"; mkdir "$OUT"
UNIT="v163-explore-$RID.service"; printf '%s\n' "$UNIT" > "$OUT/unit.txt"
systemd-run --user --unit="$UNIT" --expand-environment=no --property=MemoryMax=24G --property=CPUQuota=200% --property=TasksMax=128 --property=RuntimeMaxSec=43200 --property=Nice=15 --property=KillMode=control-group --setenv="PYTHONPATH=$PKG/src" --setenv=CUDA_VISIBLE_DEVICES= --setenv=OMP_NUM_THREADS=1 --setenv=OPENBLAS_NUM_THREADS=1 --setenv=MKL_NUM_THREADS=1 --setenv=PYTHONDONTWRITEBYTECODE=1 /bin/bash "$PKG/worker.sh" "$OUT" "$PY" -u -m v16.main --snapshot "$SNAP" --chronos "$FORMAL" --inputs "$PKG/inputs.json" --out "$OUT/results" --exploratory "$@"
echo "RUN=$OUT UNIT=$UNIT STATUS=LAUNCHED_EXPLORATORY_ONLY"
