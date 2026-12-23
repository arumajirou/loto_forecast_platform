#!/usr/bin/env bash
set -u -o pipefail
out="$1"; shift
"$@" 2>&1 | tee "$out/run.log"
rc=$?
printf '%s\n' "$rc" > "$out/exitcode.txt"
exit "$rc"
