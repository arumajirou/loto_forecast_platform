#!/usr/bin/env bash
# Fixed-SHA operator validation for the existing Wave 2 integration PR.
# No merge, push, dependency installation, database, GPU or Actions operations.
set -Eeuo pipefail
umask 077
export LC_ALL=C GH_PROMPT_DISABLED=1 GIT_TERMINAL_PROMPT=0 GIT_OPTIONAL_LOCKS=0
export PYTHONNOUSERSITE=1 PYTHONDONTWRITEBYTECODE=1
export CUDA_VISIBLE_DEVICES="" HIP_VISIBLE_DEVICES="" ROCR_VISIBLE_DEVICES=""
export HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 HF_DATASETS_OFFLINE=1
export OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 NUMEXPR_NUM_THREADS=1
unset PYTHONOPTIMIZE PYTEST_ADDOPTS GITLEAKS_CONFIG GITLEAKS_CONFIG_TOML
unset GIT_DIR GIT_WORK_TREE GIT_INDEX_FILE GIT_COMMON_DIR
unset DATABASE_URL LOTO_DATABASE_URL POSTGRES_DSN PGHOST PGPORT PGUSER PGPASSWORD PGDATABASE
[[ $# == 4 ]] || { echo "usage: $0 ROOT EXPECTED_HEAD EXPECTED_TREE SCANNER"; exit 2; }
ROOT="$(realpath -e "$1")"
HEAD="$2"
TREE="$3"
SCANNER="$(realpath -e "$4")"
REPO=arumajirou/loto_forecast_platform
BASE=9a19684358d0476bdd741af9dcda9de304a57170
BRANCH=integration/wave2-pmf-bingo5-20261216
REPAIR=be18fa41dc8da35bd7a342719c4d0adebd68778e
[[ "$HEAD" =~ ^[0-9a-f]{40}$ && "$TREE" =~ ^[0-9a-f]{40}$ ]]
[[ "$ROOT" == /mnt/e/env/ts/loto_forecast_platform ]]
PY="$ROOT/.venv/bin/python"
[[ -x "$PY" && -x "$SCANNER" ]]
for c in git gh jq timeout taskset sha256sum flock; do command -v "$c" >/dev/null; done
[[ "$("$SCANNER" version)" == 8.30.1 ]]
REMOTE="$(git -C "$ROOT" remote get-url origin)"
case "$REMOTE" in
  https://github.com/"$REPO"|https://github.com/"$REPO".git|git@github.com:"$REPO"|git@github.com:"$REPO".git|ssh://git@github.com/"$REPO".git) ;;
  *) echo "BLOCKED_ORIGIN"; exit 2 ;;
esac
RID="wave2-v12-$(date +%Y%m%d-%H%M%S)-$$"
STATE="$HOME/.local/state/loto-merge-v12"
OUT="$STATE/$RID"
mkdir -p "$OUT"
finish() {
  rc=$?
  printf '%s\n' "$rc" > "$OUT/exitcode.txt"
  printf '\nEXIT_CODE=%s\nOUT=%s\n' "$rc" "$OUT"
}
trap finish EXIT
exec > >(tee "$OUT/run.log") 2>&1
exec 8>"$STATE/wave2-validation.lock"
flock -n -x 8
WT="$OUT/worktree"
origin_state() {
  git -C "$ROOT" rev-parse HEAD
  git -C "$ROOT" status --porcelain=v1 -z --untracked-files=all | sha256sum
}
origin_state > "$OUT/original-before.txt"
api() { timeout 40 gh api --hostname github.com --method GET "$1"; }
api "repos/$REPO/branches/main" > "$OUT/main.json"
api "repos/$REPO/pulls/444" > "$OUT/pr.json"
api "repos/$REPO/actions/permissions" > "$OUT/actions.json"
api "repos/$REPO/actions/runners?per_page=100" > "$OUT/runners.json"
api "repos/$REPO/actions/runs?status=queued&per_page=100" > "$OUT/queued.json"
api "repos/$REPO/actions/runs?status=in_progress&per_page=100" > "$OUT/running.json"
jq -e --arg b "$BASE" '.commit.sha==$b' "$OUT/main.json" >/dev/null
jq -e --arg h "$HEAD" --arg b "$BASE" --arg br "$BRANCH" --arg r "$REPO" '.state=="open" and .draft==true and .head.sha==$h and .base.sha==$b and .base.ref=="main" and .head.ref==$br and .head.repo.full_name==$r' "$OUT/pr.json" >/dev/null
jq -e '.enabled==false' "$OUT/actions.json" >/dev/null
jq -e '.total_count==0 and (.runners|length)==0' "$OUT/runners.json" >/dev/null
jq -e '.total_count==0' "$OUT/running.json" >/dev/null
jq -e '(.total_count==0) or (.total_count==1 and (.workflow_runs|length)==1 and .workflow_runs[0].id==32219425864)' "$OUT/queued.json" >/dev/null
if [[ $(jq -r .total_count "$OUT/queued.json") == 1 ]]; then
  api "repos/$REPO/actions/runs/32219425864/jobs?per_page=100" > "$OUT/queued-jobs.json"
  jq -e '.total_count==0' "$OUT/queued-jobs.json" >/dev/null
fi
git -C "$ROOT" cat-file -e "$HEAD^{commit}"
[[ $(git -C "$ROOT" rev-parse "$HEAD^{tree}") == "$TREE" ]]
git -C "$ROOT" merge-base --is-ancestor "$BASE" "$HEAD"
git -C "$ROOT" merge-base --is-ancestor "$REPAIR" "$HEAD"
git -c core.hooksPath=/dev/null -C "$ROOT" worktree add --detach "$WT" "$HEAD"
cd "$WT"
[[ $(git rev-parse HEAD) == "$HEAD" && $(git rev-parse HEAD^{tree}) == "$TREE" ]]
[[ -z $(git status --porcelain) ]]
export PYTHONPATH="$WT/src:$WT"
CPUS="$("$PY" -c 'import os; print(",".join(map(str,sorted(os.sched_getaffinity(0))[:8])))')"
[[ -n "$CPUS" ]]
"$PY" -c 'import importlib.util, pathlib, sys; spec=importlib.util.find_spec("loto"); assert spec and spec.origin and pathlib.Path(spec.origin).resolve().is_relative_to(pathlib.Path(sys.argv[1]).resolve()), (spec,sys.path)' "$WT/src"
cat > "$OUT/expected-paths.txt" <<'PATHS'
docs/unified-platform/tasks/PR02.md
docs/unified-platform/tasks/PR06.md
docs/unified-platform/tasks/PR07.md
docs/unified-platform/tasks/PR08.md
docs/unified-platform/verification/pr432-20261214T151149Z.json
scripts/verify_wave2_pr444.sh
src/loto/adapters/chronos2/geometry.py
src/loto/cli_v3.py
src/loto/combinatorics/bounds.py
src/loto/combinatorics/designs.py
src/loto/combinatorics/estimate.py
src/loto/contracts_general.py
src/loto/data/integrated.py
src/loto/data/parser.py
src/loto/evaluation/metrics.py
src/loto/evaluation/parallel_campaign.py
src/loto/evaluation/raw_baselines.py
src/loto/evaluation/theory_general.py
src/loto/evaluation/unified_campaign.py
src/loto/evaluation/unified_campaign_cli.py
src/loto/features/point_in_time.py
src/loto/game/geometry.py
src/loto/kpi_lab/arms.py
src/loto/kpi_lab/negative_controls.py
src/loto/orchestration/research_v3.py
src/loto/probabilistic/compatibility.py
src/loto/probabilistic/dataset.py
src/loto/probabilistic/decoder.py
src/loto/probabilistic/lifecycle.py
src/loto/probabilistic/native.py
src/loto/probabilistic/pmf.py
src/loto/probabilistic/predictive.py
src/loto/reconciliation/hierarchy.py
src/loto/reconciliation/runtime_certification.py
tests/adapters/chronos2/test_geometry.py
tests/evaluation/test_parallel_campaign.py
tests/features/test_lottery_point_in_time.py
tests/probabilistic/test_strict_pmf_contract.py
tests/test_b04_merge_contract.py
tests/test_bingo_sections.py
tests/test_contracts_general.py
tests/test_dataset_integer_contract.py
tests/test_geometry.py
tests/test_hit_at_1_decoder.py
tests/test_metrics_general.py
tests/test_metrics_geometry_general.py
tests/test_normalized_quality_gate.py
tests/test_parser_strict_results.py
tests/test_research_v3.py
tests/test_section_decoder_strict.py
tests/test_taj21_full_evidence.py
tests/test_unified_campaign.py
PATHS
git diff --name-only "$BASE" "$HEAD" | LC_ALL=C sort > "$OUT/actual-paths.txt"
cmp "$OUT/expected-paths.txt" "$OUT/actual-paths.txt"
git diff --check "$BASE" "$HEAD"
[[ $(git rev-parse "$HEAD:src/loto/data/integrated.py") == 04fe91e8db5be8fbc1fc231b0b8abdf01d4a6364 ]]
[[ $(git rev-parse "$HEAD:src/loto/data/parser.py") == 92d58528f4a4d4356dd406c3c89b6e13625c204a ]]
[[ $(git rev-parse "$HEAD:src/loto/probabilistic/dataset.py") == 3ba5be9b8e23b257fb4dcd82d3c3b4c9def79b7b ]]
[[ $(git rev-parse "$HEAD:tests/test_dataset_integer_contract.py") == 8631fac26e70aada387e1f02907e2f7f2c51509e ]]
[[ $(git rev-parse "$HEAD:tests/test_normalized_quality_gate.py") == 7f6033218bac9c126c48ca1aa340b9ae5549e74d ]]
[[ $(git rev-parse "$HEAD:tests/test_parser_strict_results.py") == bc138df3ddb4559c74d6159d4265bbd9135147ce ]]
git diff --binary "$BASE" "$HEAD" > "$OUT/integration.diff"
timeout --kill-after=30s 300 taskset -c "$CPUS" "$SCANNER" git --log-opts="$BASE..$HEAD" --redact --no-banner --report-format json --report-path "$OUT/gitleaks-history.json" "$WT"
timeout --kill-after=30s 300 taskset -c "$CPUS" "$SCANNER" stdin --redact --no-banner --report-format json --report-path "$OUT/gitleaks-diff.json" < "$OUT/integration.diff"
echo "GITLEAKS_HISTORY_AND_DIFF=PASS"
SOURCES=(
  src/loto/adapters/chronos2/geometry.py
  src/loto/cli_v3.py
  src/loto/combinatorics/bounds.py
  src/loto/combinatorics/designs.py
  src/loto/combinatorics/estimate.py
  src/loto/contracts_general.py
  src/loto/data/integrated.py
  src/loto/data/parser.py
  src/loto/evaluation/metrics.py
  src/loto/evaluation/parallel_campaign.py
  src/loto/evaluation/raw_baselines.py
  src/loto/evaluation/theory_general.py
  src/loto/evaluation/unified_campaign.py
  src/loto/evaluation/unified_campaign_cli.py
  src/loto/features/point_in_time.py
  src/loto/game/geometry.py
  src/loto/kpi_lab/arms.py
  src/loto/kpi_lab/negative_controls.py
  src/loto/orchestration/research_v3.py
  src/loto/probabilistic/compatibility.py
  src/loto/probabilistic/dataset.py
  src/loto/probabilistic/decoder.py
  src/loto/probabilistic/lifecycle.py
  src/loto/probabilistic/native.py
  src/loto/probabilistic/pmf.py
  src/loto/probabilistic/predictive.py
  src/loto/reconciliation/hierarchy.py
  src/loto/reconciliation/runtime_certification.py
)
TESTS=(
  tests/adapters/chronos2/test_geometry.py
  tests/evaluation/test_parallel_campaign.py
  tests/features/test_lottery_point_in_time.py
  tests/probabilistic/test_strict_pmf_contract.py
  tests/test_b04_merge_contract.py
  tests/test_bingo_sections.py
  tests/test_contracts_general.py
  tests/test_dataset_integer_contract.py
  tests/test_geometry.py
  tests/test_hit_at_1_decoder.py
  tests/test_metrics_general.py
  tests/test_metrics_geometry_general.py
  tests/test_normalized_quality_gate.py
  tests/test_parser_strict_results.py
  tests/test_research_v3.py
  tests/test_section_decoder_strict.py
  tests/test_taj21_full_evidence.py
  tests/test_unified_campaign.py
  tests/test_cli_v3.py
  tests/test_contracts.py
  tests/test_metrics.py
  tests/evaluation/test_raw_baselines.py
  tests/probabilistic/test_decision_decoder.py
  tests/probabilistic/test_native_full_coverage.py
  tests/probabilistic/test_native_lifecycle.py
  tests/test_reconciliation.py
)
for p in "${SOURCES[@]}" "${TESTS[@]}"; do [[ -f "$p" ]]; done
FAIL=0
run() {
  local name="$1" limit="$2" rc=0
  shift 2
  echo "=== $name ==="
  timeout --kill-after=30s "$limit" taskset -c "$CPUS" "$@" > "$OUT/$name.log" 2>&1 || rc=$?
  printf '%s=%s\n' "$name" "$rc" | tee -a "$OUT/steps.txt"
  tail -n 12 "$OUT/$name.log"
  if ((rc != 0)); then FAIL=1; fi
}
run RUFF_FORMAT 300 "$PY" -m ruff format --check --no-cache "${SOURCES[@]}" "${TESTS[@]}"
run RUFF_LINT 300 "$PY" -m ruff check --no-cache "${SOURCES[@]}" "${TESTS[@]}"
run MYPY 600 "$PY" -m mypy --follow-imports=silent --cache-dir "$OUT/mypy-cache" "${SOURCES[@]}"
run PYTEST 3600 "$PY" -m pytest -q -p no:cacheprovider --junitxml="$OUT/pytest.xml" "${TESTS[@]}"
origin_state > "$OUT/original-after.txt"
cmp "$OUT/original-before.txt" "$OUT/original-after.txt"
[[ $(git rev-parse HEAD) == "$HEAD" && $(git rev-parse HEAD^{tree}) == "$TREE" ]]
git diff --exit-code HEAD -- >/dev/null
git status --porcelain=v1 --untracked-files=normal > "$OUT/worktree-after.txt"
api "repos/$REPO/branches/main" | jq -e --arg b "$BASE" '.commit.sha==$b' >/dev/null
api "repos/$REPO/pulls/444" | jq -e --arg h "$HEAD" '.head.sha==$h and .state=="open" and .draft==true' >/dev/null
if [[ -f "$OUT/pytest.xml" ]]; then
  if "$PY" - "$OUT/pytest.xml" > "$OUT/pytest-summary.txt" <<'PY'
import sys
import xml.etree.ElementTree as ET
root = ET.parse(sys.argv[1]).getroot()
suites = [root] if root.tag == "testsuite" else list(root.findall("testsuite"))
counts = {k: sum(int(s.attrib.get(k, 0)) for s in suites) for k in ("tests", "errors", "failures", "skipped")}
print("PYTEST_TOTAL=" + str(counts["tests"]))
print("PYTEST_PASSED=" + str(counts["tests"] - counts["errors"] - counts["failures"] - counts["skipped"]))
for k in ("errors", "failures", "skipped"):
    print("PYTEST_" + k.upper() + "=" + str(counts[k]))
cases = list(root.iter("testcase"))
critical = ("test_dataset_integer_contract", "test_normalized_quality_gate", "test_parser_strict_results")
critical_pass = True
for module in critical:
    matches = [c for c in cases if module in c.attrib.get("classname", "").split(".")]
    ok = bool(matches) and all(not any(c.find(tag) is not None for tag in ("skipped", "error", "failure")) for c in matches)
    print(f"CRITICAL_{module.upper()}={'PASS' if ok else 'FAIL'}")
    critical_pass = critical_pass and ok
if not (counts["tests"] > 0 and counts["tests"] == len(cases) and counts["errors"] == counts["failures"] == 0 and critical_pass):
    sys.exit(2)
PY
  then :; else FAIL=1; fi
else
  echo "PYTEST_JUNIT=UNAVAILABLE" > "$OUT/pytest-summary.txt"
  FAIL=1
fi
{
  printf 'RUN_ID=%s\nHEAD=%s\nTREE=%s\nBASE=%s\n' "$RID" "$HEAD" "$TREE" "$BASE"
  printf 'CPU_AFFINITY=%s\nGITLEAKS_HISTORY_AND_DIFF=PASS\n' "$CPUS"
  cat "$OUT/steps.txt"
  cat "$OUT/pytest-summary.txt"
  printf 'ORIGINAL_HEAD_AND_STATUS=UNCHANGED\n'
  if ((FAIL == 0)); then echo "FOCUSED_GATE=PASS"; else echo "FOCUSED_GATE=FAIL"; fi
  printf 'ISOLATED_WORKTREE_STATUS_ENTRIES=%s\n' "$(wc -l < "$OUT/worktree-after.txt")"
  echo "FORMAL_ACCEPTANCE=NOT_ADJUDICATED"
  echo "FULL_SUITE=NOT_RUN"
  echo "MERGE=NOT_RUN"
} | tee "$OUT/summary.txt"
(cd "$OUT"; sha256sum actual-paths.txt expected-paths.txt integration.diff steps.txt summary.txt gitleaks-history.json gitleaks-diff.json RUFF_FORMAT.log RUFF_LINT.log MYPY.log PYTEST.log pytest-summary.txt original-before.txt original-after.txt worktree-after.txt main.json pr.json actions.json runners.json queued.json running.json > SHA256SUMS; if [[ -f queued-jobs.json ]]; then sha256sum queued-jobs.json >> SHA256SUMS; fi; if [[ -f pytest.xml ]]; then sha256sum pytest.xml >> SHA256SUMS; fi; sha256sum SHA256SUMS)
exit "$FAIL"
