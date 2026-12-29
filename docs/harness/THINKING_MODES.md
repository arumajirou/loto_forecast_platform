# 思考方式の比較

同じ問題を、思考の書き方だけを変えてローカルLLMに解かせ、速度と正答率を比べる。

## 使い方

```bash
export THINKING_URL=http://127.0.0.1:PORT/upstream/MODEL   # Basalt を直接指してもよい
export THINKING_MODEL=MODEL
scripts/harness/thinking.sh check --modes core              # 数十トークンだけ使う確認
scripts/harness/thinking.sh run --modes core --out artifacts/harness/thinking/RUN --minutes 120
scripts/harness/thinking.sh report --out artifacts/harness/thinking/RUN
```

進み具合は `python3 scripts/harness/thinking_progress.py .` で見られる(記録を読むだけ)。
`report` は `report.md` と `report.html`(1つのファイルで開ける図つきの報告)を書く。
複数の測定を1ページにまとめるには、`thinking.sh html --runs フォルダ1 フォルダ2 --html まとめ.html`。
途中で止めても、同じ `run` で続きから始まる。設定か方式を変えたら `--out` も変える。
公開問題は `--public gsm8k=20 --public math500=20 --public code=20` で足せる(取得時に中身を照合する)。

## 方式

定義は `configs/harness/thinking/modes.toml` にあり、足すのに Python の変更は要らない。

| 組 | 方式 |
| --- | --- |
| `core` | 今のまま、思考なし、短いメモ、数式、疑似コード、Python実行、Rust |
| `prompt` | `core` に、詳しい自然言語、圧縮英語、JSON、論理式、Z3実行、Lean風、アセンブリを加えたもの |
| `natural` | 今のままと、英語、日本語、中国語、韓国語、スペイン語、ドイツ語で考えるもの |
| `grammar` | 数式と疑似コードを文法で強制したもの |
| `lang-think` | 10言語で考えるだけ(`r14a` など) |
| `lang-skill` | `lang-run` と Python 実行に、言語ごとの手順書(`skills/*.md`)を渡したもの(`r14s` など) |
| `lang-run` | 10言語でプログラムを書き、実行した出力を答えにする(`r14x` など) |

10言語は Go、Lua、Haskell、Common Lisp、Forth、Lean 4、Prolog、Datalog、SMT-LIB、LLVM IR。
`lang-run` の前に、`scripts/harness/thinking_tools.sh` で処理系を1つのフォルダに入れる
(管理者権限なし、約8GB。場所は `THINKING_TOOLS` で変えられる)。

- `r13` は、問題を見てPythonを書くか自分で考えるかをモデルが選ぶ。思考方式を使い分ける案。
- Datalog は clingo、SMT-LIB は Z3 で実行する。Lean 4 は型検査と `#eval` までで、問題と
  プログラムが合っていることの証明ではない。Mathlib は使わない。
- 手順書は一般的な書き方だけで、測定に使う問題の答えや例は入れない。長さの分、入力の処理も増える。
- `code` の問題は Python の関数を求めるので、`lang-run` とは一緒に使えない。
- 指示だけの方式も、思考の最初の1行をこちらで書いてから続きを書かせる。
- 文法の方式は、Basalt を `--gbnf-grammar on` で起動したときだけ動く。
- Basalt は、文法に書いた `</think>` のトークンを受け付けない(制御トークンのため)。文法は、行の後なら
  いつでも終われるように書き、繰り返しにはすべて上限を付ける。`</think>` は道具が足す。
- `r10`(Lean風)は書き方だけで、Lean では検証しない。`r09` は使う Python に `z3-solver` が要る。

## 測り方

- 時間は、入力の処理、思考、回答、プログラムの実行の合計。`code` の採点時間は含めない。
- 思考の上限は12,272トークン。達したら思考を閉じて答えさせ、「上限到達」に数える。
- 1問を全方式で解いてから次の問題に進む。方式の順番は問題ごとにずらす。
- 95%範囲は、問題を単位に取り直して計算する。サーバーのエラーは不正解に数えず、再実行する。
- 「考えた言葉」は、思考の文字と、よく使う単語から判定した言語。問題文は英語なので、ほかの言語は
  読む言葉と考える言葉が違う条件になる。
- 「文章の割合」は、普通の単語が4語以上続く部分の割合。指示が守られたかの目安。

LLM が書いたプログラムは `bwrap` で隔離し、ネットワークなし、個人のファイルなし、20秒までで動かす。
`bwrap` がなければ始めない。

## 限界

- OpenCode では測っていない。Basalt は道具と文法を1つの要求で同時に使えず、チャットAPIの文法は
  回答だけを縛る。文法の方式を日常の OpenCode で使うには、別の仕組みが要る。
- 自動生成の問題は短い。よかった方式は、実際のカードでもう一度確かめる。
