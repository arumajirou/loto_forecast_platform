#!/usr/bin/env bash
set -uo pipefail
umask 077

out="$1"
shift

"$@" 2>&1 | tee -a "$out/run.log"

codes=("${PIPESTATUS[@]}")

rc="${codes[0]}"

if [[ "$rc" == 0 && "${codes[1]}" != 0 ]]; then
    rc="${codes[1]}"
fi

printf '%s\n' "$rc" \
    > "$out/exitcode.tmp" || exit 74

mv "$out/exitcode.tmp" \
    "$out/exitcode.txt" || exit 74

exit "$rc"
