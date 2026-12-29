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

途中で止めても、同じ `run` で続きから始まる。設定か方式を変えたら `--out` も変える。
公開問題は `--public gsm8k=20 --public math500=20 --public code=20` で足せる(取得時に中身を照合する)。

## 方式

定義は `configs/harness/thinking/modes.toml` にあり、足すのに Python の変更は要らない。

| 組 | 方式 |
| --- | --- |
| `core` | 今のまま、思考なし、短いメモ、数式、疑似コード、Python実行、Rust |
| `prompt` | `core` に、詳しい自然言語、圧縮英語、JSON、論理式、Z3実行、Lean風、アセンブリを加えたもの |
| `grammar` | 数式と疑似コードを文法で強制したもの |
| `early` | 書き方は変えず、思考を早く終えるもの(指示、512/1024トークンで打ち切り、仮の答えの一致) |

- 指示だけの方式も、思考の最初の1行をこちらで書いてから続きを書かせる。
- 文法の方式は、Basalt を `--gbnf-grammar on` で起動したときだけ動く。
- `r10`(Lean風)は書き方だけで、Lean では検証しない。`r09` は使う Python に `z3-solver` が要る。

- `e02` と `e03` は、256トークン考えるごとに仮の答えを短く書かせ、2回または3回続けて同じなら思考を
  終える。仮の答えにかかった時間とトークンも含めて測る。`code` の問題では仮の答えを聞かない。

## 測り方

- 時間は、入力の処理、思考、回答、プログラムの実行の合計。`code` の採点時間は含めない。
- 思考の上限は12,272トークン。達したら思考を閉じて答えさせ、「上限到達」に数える。
- 1問を全方式で解いてから次の問題に進む。方式の順番は問題ごとにずらす。
- 95%範囲は、問題を単位に取り直して計算する。サーバーのエラーは不正解に数えず、再実行する。
- 「文章の割合」は、普通の単語が4語以上続く部分の割合。指示が守られたかの目安。

LLM が書いたプログラムは `bwrap` で隔離し、ネットワークなし、個人のファイルなし、20秒までで動かす。
`bwrap` がなければ始めない。

## 限界

- OpenCode では測っていない。Basalt は道具と文法を1つの要求で同時に使えず、チャットAPIの文法は
  回答だけを縛る。文法の方式を日常の OpenCode で使うには、別の仕組みが要る。
- 自動生成の問題は短い。よかった方式は、実際のカードでもう一度確かめる。

## 言葉にしない思考(latent)

`loto.harness.thinking.latent` は、思考の途中で単語を1つに決めず、候補の単語のベクトルを混ぜて次の
入力にする方式を比べる。Basalt は使わず、小型モデルを Transformers で直接動かす。

```bash
python -m loto.harness.thinking.latent run --model Qwen/Qwen3.5-4B --revision SHA \
  --out artifacts/harness/thinking/latent-1 --minutes 90
python -m loto.harness.thinking report --config configs/harness/latent/modes.toml \
  --out artifacts/harness/thinking/latent-1
```

- GPU を使う。LLM サーバーと同時には動かさない。`--revision` は重みのコミットSHA。
- 1問につき4方式を4回ずつ、同じ入力の16行としてまとめて動かす。
- 「秒」は、トークン数に1手の実測時間を掛けた値。方式どうしの長さの比であり、Basalt の速さではない。
- `l03`(CoTS)は論文の式から書いた。論文が別に守っている数学記号の一覧は入れていない。
