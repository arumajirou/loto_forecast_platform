#!/usr/bin/env bash
# Compare thinking modes on the local LLM: scripts/harness/thinking.sh check|run|report [options]
# THINKING_URL is the Basalt server, or llama-swap's http://127.0.0.1:PORT/upstream/MODEL.
set -Eeuo pipefail
umask 077
cd "$(dirname "$0")/../.."
PYTHONPATH="$PWD/src" exec "${THINKING_PYTHON:-.venv/bin/python}" -m loto.harness.thinking "$@"
