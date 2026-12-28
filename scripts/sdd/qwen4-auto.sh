#!/usr/bin/env bash
# spec 020: テスト作成（RED）と実装（GREEN）を、OpenCode に1枚ずつ自動で渡す。push はしない。
# 使い方: bash scripts/sdd/qwen4-auto.sh [新しく作るテストの枚数。省略すると最後まで]
# モデルを分ける場合: QWEN4_RED_MODEL=提供元/名前 QWEN4_GREEN_MODEL=提供元/名前 bash scripts/sdd/qwen4-auto.sh
# 失敗したカードは、新しい会話でカードを直してから、もう一度だけ試す（scripts/sdd/repair.py。目的と確認項目は変えられない）。
# 飛ばしたいカードがある場合: QWEN4_SKIP="T-5092 T-5093" bash scripts/sdd/qwen4-auto.sh
# 2つが違うときは切り替えを減らすため、作れるテストをまとめて作ってから実装に移る。
set -uo pipefail
cd "$(git rev-parse --show-toplevel)" || exit 1
limit=${1:-999}; QWEN4_SKIP=${QWEN4_SKIP:-}
[[ $limit =~ ^[0-9]+$ ]] || { echo "枚数は数字で指定してください"; exit 1; }
branch=$(git branch --show-current)
[[ $branch == qwen4/batch-* ]] || { echo "qwen4/batch-* ブランチで実行してください"; exit 1; }
[[ -z $(git status --porcelain) ]] || { echo "未コミットの変更があります"; exit 1; }
command -v opencode > /dev/null || { echo "opencode が見つかりません"; exit 1; }
export QWEN4_RED_MODEL=${QWEN4_RED_MODEL:-} QWEN4_GREEN_MODEL=${QWEN4_GREEN_MODEL:-}
known=$([[ -n $QWEN4_RED_MODEL$QWEN4_GREEN_MODEL ]] && opencode models 2> /dev/null)
for name in $QWEN4_RED_MODEL $QWEN4_GREEN_MODEL; do
  [[ -z $known ]] || grep -qFx "$name" <<< "$known" ||
    { echo "モデルが見つかりません: $name（opencode models で確認してください）"; exit 1; }
done
phase=green; [[ $QWEN4_RED_MODEL == "$QWEN4_GREEN_MODEL" ]] || phase=red
logs="${QWEN4_LOGS:-$HOME/qwen4-logs}/$(date +%Y%m%d-%H%M%S)"; mkdir -p "$logs"
model=specs/020-local-llm-delivery/model/backlog.yaml
tried=" "; written=0; job=""; server_errors=0
for name in ${QWEN4_SKIP//,/ }; do
  grep -qxF "  - id: $name" "$model" || { echo "QWEN4_SKIP のカードがありません: $name"; exit 1; }
  tried+="green:$name red:$name "
done
trap interrupted INT TERM
py() { uv run --no-sync python "scripts/sdd/$1.py" "${@:2}"; }
note() { echo "$*" | tee -a "$logs/summary.txt"; }

pick() { # まだ試していない先頭のカード番号
  local id _
  while read -r id _; do
    [[ -n $id && $tried != *" $1:$id "* ]] && { echo "$id"; return; }
  done < "$logs/$1.txt"
}

undo() { # 失敗した変更をパッチに残してから戻す
  git add -A
  git diff --cached --quiet && return
  git diff --cached --binary > "$logs/$1.patch"
  git apply -R --index "$logs/$1.patch" || { echo "変更を戻せませんでした: $logs/$1.patch"; exit 1; }
}

interrupted() { # 途中の変更を残すと次の実行が始められないので、パッチに残して戻す
  trap '' INT TERM
  [[ -n $job ]] && kill "$job" 2> /dev/null && wait "$job" 2> /dev/null
  undo interrupted
  echo "中断しました。途中の変更は戻しました。ログ: $logs"
  exit 130
}

llm() { # llm ログ 制限時間 表題 プロンプト 指示 : LLM側のエラーで終わったら 1
  local log=$1 seconds=$2 shown model=$QWEN4_GREEN_MODEL
  [[ $3 == *-red-* ]] && model=$QWEN4_RED_MODEL
  : > "$log"
  timeout "$seconds" opencode run ${model:+-m "$model"} --title "$3" --file "$4" "$5" < /dev/null > "$log" 2>&1 &
  job=$!
  tail -n +1 -f --pid="$job" "$log" & shown=$!
  while kill -0 "$job" 2> /dev/null; do
    # 同じ会話の中で生成エラーが続くと回復しにくいので、5回目の再試行で打ち切る
    grep -q 'retrying (attempt 5): generation failed' "$log" && kill "$job" 2> /dev/null
    sleep 1
  done
  wait "$job" 2> /dev/null; job=""
  wait "$shown" 2> /dev/null
  ! grep -qE 'retrying \(attempt 5\): generation failed|^Error: generation failed' <(tail -n 5 "$log")
}

ask() { # ask 名前 制限時間 指示 検査コマンド... : 最大2回。合格なら 0、不合格なら 1、LLM側のエラーが続いたら 2
  local name=$1 seconds=$2 order=$3 try=1 run=0 broken=0 healthy head; shift 3
  local prompt="$logs/$name.md"
  head=$(git rev-parse HEAD)
  while ((try <= 2)); do
    run=$((run + 1)); healthy=yes
    echo "== $name ($try 回目)"
    llm "$logs/$name-$run.log" "$seconds" "$name-$run" "$prompt" "$order" || healthy=no
    [[ $(git rev-parse HEAD) == "$head" && $(git branch --show-current) == "$branch" ]] ||
      { echo "モデルが git の履歴を変えたので止めました"; exit 1; }
    tries=$try
    "$@" > "$logs/$name-check.txt" 2>&1 && return 0
    tail -n 40 "$logs/$name-check.txt"
    if [[ $healthy == no ]]; then # カードの失敗には数えない
      broken=$((broken + 1))
      ((broken >= 2)) && return 2
      echo "LLM側のエラーです。新しい会話でやり直します"
      sleep "${QWEN4_PAUSE:-30}"
    else
      try=$((try + 1))
    fi
    prompt="$logs/$name-retry.md"
    { cat "$logs/$name.md"
      printf '\n# Previous attempt failed\nThe files may be partly written. Read them first, then make the smallest fix.\n```\n'
      tail -n 40 "$logs/$name-check.txt"; printf '```\n'; } > "$prompt"
  done
  return 1
}

postpone() { # LLM側のエラーが続いたカードを後回しにする。2枚続いたらサーバーの問題とみなして止める
  undo "$1-llm-error"
  note "$1 後回し（LLM側のエラーが続いたため。カードの不合格ではありません）"
  server_errors=$((server_errors + 1))
  ((server_errors < 2)) && return
  note "別のカードでもLLM側のエラーが続いたので、一括実行を止めました"
  echo "LLMサーバーを確認してから、同じコマンドをもう一度実行してください。ログ: $logs"
  exit 3
}

last_words() { # 最後の会話の終わりの部分。カードの矛盾に気づいたときの説明が入っている
  local newest
  newest=$(ls -t "$logs/$1"-[0-9]*.log 2> /dev/null | head -n 1)
  [[ -n $newest ]] && tail -c 6000 "$newest" | sed 's/\x1b\[[0-9;]*[A-Za-z]//g' > "$logs/$1-last-words.txt"
}

repair() { # repair カード 段階 失敗の報告... : 新しい会話でカードを直す。直したら 0
  local card=$1 stage=$2 name="$1-red-repair-$2" result reason; shift 2
  py repair pack "$card" "$stage" "$@" > "$logs/$name.md" 2> "$logs/$name-pack.txt" ||
    { note "$card カード修正 しない（$(head -n 1 "$logs/$name-pack.txt")）"; return 1; }
  began=$SECONDS
  ask "$name" 15m "Decide whether the attached card needs a repair and write the proposal file. Follow its rules exactly. Never write code or tests. Do not open scripts/sdd." \
    py repair check "$card" "$stage"; result=$?
  ((result == 2)) && { postpone "$name"; return 1; }
  server_errors=0
  if ((result != 0)) || ! py repair apply "$card" "$stage" > "$logs/$name-apply.txt" 2>&1; then
    undo "$name-failed"
    note "$card カード修正 合格=no 試行=$tries $((SECONDS - began))秒"
    return 1
  fi
  reason=$(sed -n 's/^REASON: //p' "$logs/$name-apply.txt")
  if grep -q '^REPAIR: none' "$logs/$name-apply.txt"; then
    undo "$name-none"
    note "$card カード修正 不要 $((SECONDS - began))秒 理由: $reason"
    return 1
  fi
  git add -A && git commit -qm "fix(sdd): repair card $card with local LLM ($stage)" -m "$reason" ||
    { echo "$card のカード修正をコミットできませんでした"; exit 1; }
  note "$card カード修正 合格=yes 試行=$tries $((SECONDS - began))秒 理由: $reason"
  [[ $stage == pre ]] && return 0
  # もう一度同じカードを試す。前の試行のログは残す
  mkdir -p "$logs/before-repair/$card-$stage"; mv "$logs/$card"-* "$logs/before-repair/$card-$stage/"
  [[ $tried == *" red:$card "* ]] && written=$((written - 1))
  tried=${tried// red:$card / }; tried=${tried// green:$card / }
}

while :; do
  py backlog next > "$logs/green.txt" && py red next > "$logs/red.txt" ||
    { echo "カードの一覧を読めませんでした"; exit 1; }
  began=$SECONDS; tries=0
  green=$(pick green); red=""
  ((written < limit)) && red=$(pick red)
  if [[ $QWEN4_RED_MODEL == "$QWEN4_GREEN_MODEL" ]]; then phase=green; fi
  # 今の作業にカードが残っていれば続け、なくなったらもう一方に移る
  [[ $phase == green && -z $green ]] && phase=red
  [[ $phase == red && -z $red ]] && phase=green
  card=${!phase}
  if [[ $phase == green && -n $card ]]; then
    tried+="green:$card "
    py backlog start "$card" > "$logs/$card-green.md" || { note "$card 実装 開始できず"; undo "$card-start"; continue; }
    ask "$card-green" 20m "Implement the attached card. Follow its rules exactly. Never edit the test." \
      py backlog check "$card"; result=$?
    ((result == 2)) && { postpone "$card-green"; continue; }
    server_errors=0
    if ((result == 0)); then
      found=$(py red mutants "$card" 2>&1 | tee "$logs/$card-mutants.txt" | sed -n 's/^MUTANTS: //p')
      sed -i "/^  - id: $card\$/,/^    state:/ s/^    state: ready\$/    state: done/" "$model"
      py backlog render > /dev/null && git add -A &&
        git commit -qm "feat: implement $card with local LLM" -m "Model: ${QWEN4_GREEN_MODEL:-default}" ||
        { echo "$card は合格しましたが、コミットできませんでした"; exit 1; }
      note "$card 実装 合格=yes 試行=$tries 誤り検出=${found:-測定できず} $((SECONDS - began))秒"
    else
      undo "$card-green-failed"
      note "$card 実装 合格=no 試行=$tries $((SECONDS - began))秒（テストの誤りの可能性もあり、要確認）" \
        "$(sed -n 's/^COMMAND: /落ちた検査: /p' "$logs/$card-green-check.txt")"
      last_words "$card-green"
      repair "$card" green "$logs/$card-green-check.txt" "$logs/$card-green-last-words.txt" "$logs/$card-green-failed.patch"
    fi
  elif [[ -n $card ]]; then
    tried+="red:$card "; written=$((written + 1))
    # 矛盾の候補が書かれたカードは、テストを作る前に点検する
    py repair next | grep -q "^$card " && { repair "$card" pre; began=$SECONDS; tries=0; }
    py red pack "$card" > "$logs/$card-red.md" || { note "$card テスト 開始できず"; continue; }
    ask "$card-red" 30m "Write the RED test and the draft for the attached card. Follow its rules exactly. Never write product code. Do not open scripts/sdd." \
      py red check "$card"; result=$?
    ((result == 2)) && { written=$((written - 1)); postpone "$card-red"; continue; }
    server_errors=0
    if ((result == 0)) && py red accept "$card" > "$logs/$card-accept.txt" 2>&1; then
      git add -A && git commit -qm "test: add RED test for $card with local LLM" ||
        { echo "$card のテストをコミットできませんでした"; exit 1; }
      note "$card テスト 合格=yes 試行=$tries $((SECONDS - began))秒"
    else
      undo "$card-red-failed"
      note "$card テスト 合格=no 試行=$tries $((SECONDS - began))秒"
      last_words "$card-red"
      repair "$card" red "$logs/$card-red-check.txt" "$logs/$card-accept.txt" "$logs/$card-red-last-words.txt" "$logs/$card-red-failed.patch"
    fi
  else
    break
  fi
done
echo "=== 結果"; cat "$logs/summary.txt" 2> /dev/null || echo "渡せるカードはありません"
echo "ログ: $logs"; git log --oneline -n 10
