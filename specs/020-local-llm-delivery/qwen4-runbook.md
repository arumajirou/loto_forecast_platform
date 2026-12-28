# Qwen4 実行手順

1枚のカードを、新しい会話1回で処理します。会話を使い回すと前の内容が残り、遅くなり、間違いも増えます。

## 準備（最初に1回）

作業用のフォルダーを作り、その中で環境を用意します。`BASE` はこの資料が入っているブランチです。
統合前は `origin/claude/project-thread-x6lrop`、統合後は `origin/main` を使います。

```bash
git worktree add ../qwen4-T-5001 -b qwen4/T-5001 BASE
```

```bash
uv sync --frozen --extra dev --extra auto-campaign
```

以後は `uv run --no-sync` を使います。`uv run` だけで実行すると、追加した依存が外れてテストが読み込めません。

## 1枚の流れ

着手できるカードを表示します。

```bash
uv run --no-sync python scripts/sdd/backlog.py next
```

カードを開始し、Qwen4 に渡す文章をファイルに保存します。

```bash
uv run --no-sync python scripts/sdd/backlog.py start T-5001 > "${TMPDIR:-/tmp}/T-5001.md"
```

OpenCode に渡します。すでに読み込まれているモデルを使い、`-m` で別のモデルを指定しないでください。
別のモデルを指定すると、読み込み直しが起きることがあります。

```bash
opencode run --title T-5001 --file "${TMPDIR:-/tmp}/T-5001.md" "Implement the attached card. Follow its rules exactly."
```

終わったら人または別の担当が検査を実行します。Qwen4 の報告だけで合格にしません。

```bash
uv run --no-sync python scripts/sdd/backlog.py check T-5001
```

`STATUS: EXECUTED` なら差分を読み、コミットして PR を作ります。Qwen4 はコミットも送信もしません。
統合したら `model/backlog.yaml` の `state` を `done` にし、`render` を実行します。次のカードが `next` に出ます。

## 速く正確に動かすための決まり

| 決まり | 理由 |
|---|---|
| 渡す文章は最大 32,000 文字（約 8,000 トークン） | 読み込みが短く、注意が散らない |
| 必要な行だけを入れ、リポジトリ全体を検索させない | 道具の呼び出し回数を減らす |
| 規則、カード、テスト、コードの順で固定する | 先頭の規則が毎回同じなので、サーバーが対応していれば再利用できる |
| 変更は最大 3 ファイル、200 行 | 差分を確認しやすい |
| 温度は低くする（0 から 0.2） | 同じ入力で同じ結果に近づける |
| 考える長さに上限があれば短くする | 仕様はカードで決まっている |
| 同時に動かすのは1枚 | GPU は1枚で、書き込み役も1つにする |
| 修正は最大 5 回、同じ失敗が2回なら停止 | 同じ所を回り続けるのを防ぐ |

温度と考える長さの値は提案です。このモデルでの比較測定はしていません。

## 止まったとき

| 状態 | 対応 |
|---|---|
| BLOCKED: outside allowed_paths | 余分な変更を人が確認して戻す。必要な変更ならカードを直す |
| BLOCKED: frozen test was changed | 変更を捨て、新しい作業フォルダーでやり直す |
| FAILED が続く | 失敗の末尾だけを新しい会話に1回渡す。それでも失敗したらカードを分割する |
| 規則とテストが矛盾 | テスト作成者がカードかテストを直し、もう一度固定する |

## Qwen4 に渡さない作業

`needs_red`、`needs_owner`、`needs_runtime` のカード、データベースへの書き込み、GPU の予測、モデルの取得、
`uv.lock` と `pyproject.toml` の変更、未公開区間の採点、PR の統合は渡しません。
