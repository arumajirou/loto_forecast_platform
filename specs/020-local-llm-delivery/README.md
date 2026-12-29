# 020: ローカルLLM（Qwen4）に修正を任せるための資料

親 issue #479 の修正を、Qwen4 が1枚ずつ進めるための仕様です。#488 は所有者の判断なので含みません。

| 読むもの | 内容 |
|---|---|
| [qwen4-runbook.md](qwen4-runbook.md) | 実行手順。最初に読みます |
| [red-author-rules.md](red-author-rules.md) | Qwen4 がテストを書くときの規則 |
| [board.md](board.md) | 全 issue の進み具合とカードの一覧 |
| [tdd.md](tdd.md) | テストの作り方、固定、合格の条件 |
| [ddd.md](ddd.md) | 用語、責任の境界、守る条件 |
| [mdd.md](mdd.md) | 1つの YAML からカードと GitHub の表示を作る仕組み（モデル駆動開発） |
| [requirements.md](requirements.md) | この仕組みの要件とテストの対応 |
| [implementer-rules.md](implementer-rules.md) | Qwen4 に毎回渡す短い規則 |
| [model/backlog.yaml](model/backlog.yaml) | 全カードの元データ。編集するのはここだけです |

テスト作成と実装は、どちらも Qwen4 が別々の会話で行います。`scripts/sdd/qwen4-auto.sh` が順に渡します。
T-5161、T-5173、T-5221 のテストは、所有者の準備（使い捨てデータベース、公式の時刻、重みのハッシュ）が済むまで作りません。
