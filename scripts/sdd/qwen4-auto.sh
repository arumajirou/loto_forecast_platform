#!/usr/bin/env bash
# spec 020: テスト作成（RED）と実装（GREEN）を、OpenCode に1枚ずつ自動で渡す。push はしない。
# 使い方: bash scripts/sdd/qwen4-auto.sh [新しく作るテストの枚数。省略すると最後まで]
# モデルを分ける場合: QWEN4_RED_MODEL=提供元/名前 QWEN4_GREEN_MODEL=提供元/名前 bash scripts/sdd/qwen4-auto.sh
# 失敗したカードは、新しい会話でカードを直してから、もう一度だけ試す（scripts/sdd/repair.py。目的と確認項目は変えられない）。
# 合格したカードごとに、終わったカードのテストも流す。最後に全体テストを1回流し、始める前になかった失敗だけを知らせる。
# 最後の全体テストを省く場合: QWEN4_FULL=no bash scripts/sdd/qwen4-auto.sh
# 失敗を覚えて同じ失敗でやり直しをやめる場合（harness-optimization-platform の経験記憶。省略すると今までどおり）:
#   QWEN4_MEMORY=/path/to/scripts/experience_memory/experience.sh bash scripts/sdd/qwen4-auto.sh
# 飛ばしたいカードがある場合: QWEN4_SKIP="T-5092 T-5093" bash scripts/sdd/qwen4-auto.sh
# 2つが違うときは切り替えを減らすため、作れるテストをまとめて作ってから実装に移る。
set -uo pipefail
cd "$(git rev-parse --show-toplevel)" || exit 1
limit=${1:-999}; QWEN4_SKIP=${QWEN4_SKIP:-}
# 考える深さ: 1回目だけこの指定を使い、不合格なら指定なし（今の深さ）で最大2回やり直す。段階ごとの指定が優先
fast_red=${QWEN4_FAST_RED-${QWEN4_FAST:-}}; fast_green=${QWEN4_FAST_GREEN-${QWEN4_FAST:-}}
fast_repair=${QWEN4_FAST_REPAIR-${QWEN4_FAST:-}}; variant_flag=""
if [[ -n $fast_red$fast_green$fast_repair ]]; then
  # 版によって指定の書き方が違う: --variant low または モデル名#low
  if opencode run --help 2>&1 | grep -q -- '--variant'; then variant_flag=yes
  elif [[ -z $QWEN4_RED_MODEL || -z $QWEN4_GREEN_MODEL ]]; then
    echo "考える深さを変えるときは QWEN4_RED_MODEL と QWEN4_GREEN_MODEL も指定してください"; exit 1
  fi
fi
# 共用サーバーを使う版では、会話だけを確実に止められるように専用のサーバーで動かす
standalone=""; opencode run --help 2>&1 | grep -q -- '--standalone' && standalone=--standalone
stall=${QWEN4_STALL:-360} # この秒数だけファイルに変更がない会話は打ち切り、新しい会話でやり直す
[[ $stall =~ ^[1-9][0-9]*$ ]] || { echo "QWEN4_STALL は秒数で指定してください"; exit 1; }
[[ $limit =~ ^[0-9]+$ ]] || { echo "枚数は数字で指定してください"; exit 1; }
branch=$(git branch --show-current)
[[ $branch == qwen4/batch-* ]] || { echo "qwen4/batch-* ブランチで実行してください"; exit 1; }
[[ -z $(git status --porcelain) ]] || { echo "未コミットの変更があります"; exit 1; }
field() { tr '\0' ' ' 2> /dev/null < "/proc/$1/cmdline"; }

leftovers() { # このフォルダーで動いている、前の一括実行の会話とスクリプト。手で開いた OpenCode は含めない
  local path pid shown
  for path in /proc/[0-9]*; do
    pid=${path#/proc/}
    [[ $pid == "$$" || $(readlink "$path/cwd" 2> /dev/null) != "$PWD" ]] && continue
    shown=$(field "$pid")
    [[ $shown =~ opencode.*\ run\ .*--title\ T-[0-9]{4}- || $shown =~ ^[^\ ]*bash\ [^\ ]*qwen4-auto\.sh ]] || continue
    [[ $(ps -o ppid= -p "$pid" 2> /dev/null | tr -d ' ') == "$$" ]] || echo "$pid ${shown:0:100}"
  done
}
found=$(leftovers)
[[ -z $found ]] || {
  printf '前の一括実行がまだ動いています。次のプロセスが終わってから始めてください（先頭の数字がプロセス番号）\n%s\n' "$found"
  while read -r pid _; do
    [[ $(ps -o stat= -p "$pid") == T* ]] || continue
    group=$(ps -o pgid= -p "$pid" | tr -d ' ')
    echo "$pid は一時停止中です。再開させてから止めてください: kill -CONT -- -$group; kill $pid"
  done <<< "$found"
  exit 1
}
memory=${QWEN4_MEMORY:-}
[[ -z $memory || -x $memory ]] || { echo "QWEN4_MEMORY が実行できるファイルではありません: $memory"; exit 1; }
command -v opencode > /dev/null || { echo "opencode が見つかりません"; exit 1; }
export QWEN4_RED_MODEL=${QWEN4_RED_MODEL:-} QWEN4_GREEN_MODEL=${QWEN4_GREEN_MODEL:-}
known=$([[ -n $QWEN4_RED_MODEL$QWEN4_GREEN_MODEL ]] && opencode models 2> /dev/null)
for name in $QWEN4_RED_MODEL $QWEN4_GREEN_MODEL; do
  [[ -z $known ]] || grep -qFx "${name%%#*}" <<< "$known" ||
    { echo "モデルが見つかりません: $name（opencode models で確認してください）"; exit 1; }
done
phase=green; [[ $QWEN4_RED_MODEL == "$QWEN4_GREEN_MODEL" ]] || phase=red
logs="${QWEN4_LOGS:-$HOME/qwen4-logs}/$(date +%Y%m%d-%H%M%S)"; mkdir -p "$logs"
model=specs/020-local-llm-delivery/model/backlog.yaml
thought=0; checked=""; tried=" "; written=0; job=""; job_number=0; server_errors=0
for name in ${QWEN4_SKIP//,/ }; do
  grep -qxF "  - id: $name" "$model" || { echo "QWEN4_SKIP のカードがありません: $name"; exit 1; }
  tried+="green:$name red:$name "
done
first=$(git rev-parse HEAD)
trap interrupted INT TERM HUP
# Ctrl+Z で一時停止すると、停止の合図も後片付けも届かなくなるので効かないようにする。会話や検査にも引き継がれる
trap '' TSTP
# モデルが書いたコマンドや検査が画面を撮れないようにする（python の import 文をシェルで動かすと ImageMagick が撮る）
unset DISPLAY WAYLAND_DISPLAY XAUTHORITY
py() { uv run --no-sync python "scripts/sdd/$1.py" "${@:2}"; }
check_code() { # カードの検査に通ったら、前のカードのテストを壊していないかも調べる
  py backlog check "$1" && py earlier card "$1"
}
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

changes() { git -c core.quotepath=off status --porcelain --untracked-files=all --no-renames | cut -c4-; }

strange() { # 検査が始まった後に増えたファイル、1MBを超えるファイル、画像などのバイナリ
  local file
  while IFS= read -r -d '' file; do
    if [[ $file != specs/020-local-llm-delivery/* ]] && ! grep -qxF -- "$file" <<< "$checked" ||
      (($(git cat-file -s ":$file") > 1000000)) ||
      [[ $(git diff --cached --numstat -- ":(literal)$file") == -* ]]; then echo "$file"; fi
  done < <(git diff --cached --name-only --no-renames --diff-filter=AM -z)
}

save() { # save コミットの文... : おかしなファイルが混ざっていたらコミットせず、変更を戻して 1
  local odd
  git add -A
  odd=$(strange)
  if [[ -n $odd ]]; then
    note "$card コミットしない（余分か大きすぎるファイル: ${odd//$'\n'/, }）"
    undo "$card-$phase-refused"
    return 1
  fi
  git commit -qm "$@" || { echo "$card をコミットできませんでした"; exit 1; }
}

family() { # 会話のプロセスと、その子や孫。親が先に終わったものは、引き継がれた印（QWEN4_LLM）で見つける
  local path pid
  {
    ps -eo pid=,ppid=,pgid= | awk -v job="$job" '
      { parent[$1] = $2; group[$1] = $3 }
      END { for (p in parent) for (q = p; q > 1; q = parent[q])
              if (q == job || group[q] == job) { print p; break } }'
    for path in /proc/[0-9]*; do
      grep -qzxF "QWEN4_LLM=$$-$job_number" "$path/environ" 2> /dev/null && echo "${path#/proc/}"
    done
  } | sort -u | while read -r pid; do
    # OpenCode が裏で動かす共用サーバーは、手で開いた画面も使うので止めない
    [[ -z $standalone && $(field "$pid") =~ opencode.*\ (serve|service)( |$) ]] || echo "$pid"
  done
}

alive() { # 渡した番号のうち、まだ動いているもの（終了済みで回収待ちのものは除く）
  [[ $# -eq 0 ]] || ps -o pid=,stat= -p "$(IFS=,; echo "$*")" 2> /dev/null | awk '$2 !~ /^Z/ { print $1 }'
}

stop_job() { # 会話を子や孫まで止め、終わったことを確かめる。15秒で止まらなければ 1
  local signal second pids=""
  [[ -n $job ]] || return 0
  for signal in TERM KILL; do
    for second in 1 2 3 4 5 6 7 8 9 10; do
      pids=$(alive $(printf '%s\n' $pids $(family) | sort -u))
      [[ -z $pids ]] && { wait "$job" 2> /dev/null; job=""; return 0; }
      [[ $second == 1 || $signal == KILL ]] && kill -s "$signal" $pids 2> /dev/null
      sleep 0.5
    done
  done
  echo "会話のプロセスを止められませんでした。変更は戻していません。プロセス番号:" $pids
  return 1
}

interrupted() { # 途中の変更を残すと次の実行が始められないので、パッチに残して戻す
  trap '' INT TERM HUP
  stop_job || exit 1
  undo interrupted
  echo "中断しました。途中の変更は戻しました。ログ: $logs"
  exit 130
}

files_now() { # 作業中のファイルの状態。書き込みがあったかを見るために使う
  { git status --porcelain; git ls-files -mo --exclude-standard -z | xargs -0r stat -c '%n %y %s' 2> /dev/null; } | cksum
}

llm() { # llm ログ 制限時間 表題 プロンプト 指示 考える深さ : LLM側のエラーで終わったら 1
  local log=$1 seconds=$2 shown model=$QWEN4_GREEN_MODEL files changed=$SECONDS now begin=$SECONDS level=$6 extra=()
  [[ $3 == *-red-* ]] && model=$QWEN4_RED_MODEL
  if [[ -n $level && -n $variant_flag ]]; then extra=(--variant "$level")
  elif [[ -n $level ]]; then model="${model%%#*}#$level"; fi
  : > "$log"
  job_number=$((job_number + 1))
  QWEN4_LLM="$$-$job_number" timeout -k 10 "$seconds" opencode run $standalone ${model:+-m "$model"} "${extra[@]}" --title "$3" --file "$4" "$5" < /dev/null > "$log" 2>&1 &
  job=$!
  tail -n +1 -f --pid="$job" "$log" & shown=$!
  files=$(files_now); now=$files; look=$((SECONDS + 1))
  while kill -0 "$job" 2> /dev/null; do
    # 同じ会話の中で生成エラーが続くと回復しにくいので、5回目の再試行で打ち切る
    grep -q 'retrying (attempt 5): generation failed' "$log" && break
    # 同じ検討を繰り返す会話は、制限時間を待たずに打ち切る
    ((SECONDS >= look)) && { now=$(files_now); look=$((SECONDS + 5)); }
    [[ $now != "$files" ]] && { files=$now; changed=$SECONDS; }
    if ((SECONDS - changed >= stall)); then
      echo "STALLED: no file changed for $stall seconds, so this conversation was ended" | tee "$log.stalled"
      break
    fi
    sleep 1
  done
  stop_job || exit 1 # 正常に終わったときも、会話が残したプロセスを片付ける
  wait "$shown" 2> /dev/null
  thought=$((thought + SECONDS - begin))
  ! grep -qE 'retrying \(attempt 5\): generation failed|^Error: generation failed' <(tail -n 5 "$log")
}

remember() { # remember 名前 試行 秒 [--passed] : 前と同じ失敗なら 0。記憶が壊れていても一括実行は止めない
  local name=$1 try=$2 seconds=$3 used=$QWEN4_GREEN_MODEL; shift 3
  [[ -n $memory && $name =~ ^(T-[0-9]{4})-(red|green)$ ]] || return 1
  [[ ${BASH_REMATCH[2]} == red ]] && used=$QWEN4_RED_MODEL
  "$memory" record "${BASH_REMATCH[1]}" "${BASH_REMATCH[2]}" --given "$logs/$name.md" --run "${logs##*/}" \
    --attempt "$try" --report "$logs/$name-check.txt" --seconds "$seconds" --model "$used" "$@" \
    >> "$logs/memory.txt" 2>&1
  (($? == 10))
}

ask() { # ask 名前 制限時間 指示 検査コマンド... : 最大2回（1回目を短く考えるときは3回）。合格なら 0、不合格なら 1、LLM側のエラーが続いたら 2
  local name=$1 seconds=$2 order=$3 try=1 run=0 broken=0 healthy head fast=$fast_green level most=2; shift 3
  [[ $name == *-red ]] && fast=$fast_red
  [[ $name == *-repair-* ]] && fast=$fast_repair
  [[ -n $fast ]] && most=3
  thought=0
  local prompt="$logs/$name.md" spent=0
  if [[ -n $memory && $name =~ ^(T-[0-9]{4})-(red|green)$ ]]; then # 前の実行での失敗を最初の指示に添える
    "$memory" recall "${BASH_REMATCH[1]}" "${BASH_REMATCH[2]}" --given "$prompt" \
      > "$logs/$name-recall.md" 2>> "$logs/memory.txt" && [[ -s $logs/$name-recall.md ]] &&
      { cat "$prompt" "$logs/$name-recall.md" > "$logs/$name-first.md"; prompt="$logs/$name-first.md"; }
  fi
  head=$(git rev-parse HEAD)
  while ((try <= most)); do
    run=$((run + 1)); healthy=yes; level=""
    ((try == 1)) && level=$fast
    echo "== $name ($try 回目${level:+、考える深さ $level})"
    spent=$thought
    llm "$logs/$name-$run.log" "$seconds" "$name-$run" "$prompt" "$order" "$level" || healthy=no
    [[ $(git rev-parse HEAD) == "$head" && $(git branch --show-current) == "$branch" ]] ||
      { echo "モデルが git の履歴を変えたので止めました"; exit 1; }
    tries="$try${level:+($level)}"
    checked=$(changes) # この一覧は次の検査が調べる。検査の途中で増えたファイルは save が見つける
    if "$@" > "$logs/$name-check.txt" 2>&1; then
      remember "$name" "$try" "$((thought - spent))" --passed
      return 0
    fi
    tail -n 40 "$logs/$name-check.txt"
    if [[ $healthy == no ]]; then # カードの失敗には数えない
      broken=$((broken + 1))
      ((broken >= 2)) && return 2
      echo "LLM側のエラーです。新しい会話でやり直します"
      sleep "${QWEN4_PAUSE:-30}"
    else
      # 打ち切った会話は何も書いていないだけなので、同じ失敗には数えない
      if [[ ! -f $logs/$name-$run.log.stalled ]] && remember "$name" "$try" "$((thought - spent))"; then
        note "$name 同じ失敗が続いたので、やり直しをやめてカードの点検に回す（$try 回目）"
        return 1
      fi
      try=$((try + 1))
    fi
    [[ -f $logs/$name-$run.log.stalled ]] && note "$name $run 回目の会話を打ち切り（${stall}秒間ファイルの変更なし）"
    prompt="$logs/$name-retry.md"
    { cat "$logs/$name.md"
      printf '\n# Previous attempt failed\nThe files may be partly written. Read them first, then make the smallest fix.\n```\n'
      tail -n 40 "$logs/$name-check.txt"; printf '```\n'
      [[ -f $logs/$name-$run.log.stalled ]] &&
        printf 'That conversation was ended because it kept thinking and changed no file. Write the files first, now. Settle every open question with the smallest reading.\n'
    } > "$prompt"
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
  save "fix(sdd): repair card $card with local LLM ($stage)" -m "$reason" || return 1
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
      check_code "$card"; result=$?
    ((result == 2)) && { postpone "$card-green"; continue; }
    server_errors=0
    if ((result == 0)); then
      found=$(py red mutants "$card" 2>&1 | tee "$logs/$card-mutants.txt" | sed -n 's/^MUTANTS: //p')
      sed -i "/^  - id: $card\$/,/^    state:/ s/^    state: ready\$/    state: done/" "$model"
      py backlog render > /dev/null || { echo "$card は合格しましたが、カードの一覧を更新できませんでした"; exit 1; }
      save "feat: implement $card with local LLM" -m "Model: ${QWEN4_GREEN_MODEL:-default}, attempt $tries" || continue
      note "$card 実装 合格=yes 試行=$tries 誤り検出=${found:-測定できず} $((SECONDS - began))秒（うちLLM $thought秒）"
    else
      undo "$card-green-failed"
      note "$card 実装 合格=no 試行=$tries $((SECONDS - began))秒（テストの誤りの可能性もあり、要確認）" \
        "$(sed -n 's/^COMMAND: /落ちた検査: /p' "$logs/$card-green-check.txt" | tail -n 1)" \
        "$(grep -q '^BROKEN: ' "$logs/$card-green-check.txt" && echo '（前のカードのテストを壊したため）')"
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
      save "test: add RED test for $card with local LLM" -m "Attempt $tries" || continue
      note "$card テスト 合格=yes 試行=$tries $((SECONDS - began))秒（うちLLM $thought秒）"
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
if [[ ${QWEN4_FULL:-yes} != no && $(git rev-parse HEAD) != "$first" ]]; then
  echo "== 全体テスト（数分から十数分かかります）"
  py earlier full "$first" > "$logs/full-tests.txt" 2>&1; result=$?
  counts=$(sed -n 's/^EARLIER_TESTS: //p' "$logs/full-tests.txt")
  note "全体テスト ${counts:-実行できず（$logs/full-tests.txt）}"
  ((result == 1)) && sed -n 's/^BROKEN: /  新しい失敗: /p' "$logs/full-tests.txt" | tee -a "$logs/summary.txt"
fi
echo "=== 結果"; cat "$logs/summary.txt" 2> /dev/null || echo "渡せるカードはありません"
echo "ログ: $logs"; git log --oneline -n 10
