# ディレクトリ構成 / Directory Structure

```text
status_class: DESIGN_CONTRACT
as_of: 2026-12-24
```

この資料は、リポジトリの大きな区分だけを説明します。全ファイルの一覧は頻繁に変わるため、手作業では管理しません。必要なときは、固定したcommitから生成してください。

## 主な区分

```text
src/loto/      Pythonパッケージ本体
tests/         自動テスト
docs/          現行資料と過去の記録
specs/         日付付きの仕様と実装計画
configs/       実験・実行の設定
environments/  library別に分離した実行環境の定義
scripts/       研究、検証、監査、運用の実行入口
tools/         個別工程の補助tool
deploy/        service、監視、配備用の資材
migrations/    database schemaの変更履歴
.github/       GitHub workflowとリポジトリ運用の設定
```

## パッケージ内の境界

`src/loto/**`は、資料の名前ではなく実装上の責務で分かれています。例として、data、features、models、evaluation、orchestration、registry、prediction sealing、runtime certification、observability、各libraryのadapterと`*_campaign`があります。

資料と用語が違うという理由だけで、sourceのディレクトリ名を変更しないでください。名前が違う場合は、根拠のある対応関係を資料側に書きます。同名の資料がないことだけで、未実装とは判断しません。

## 資料の境界

- 現行資料の入口は[docs/README.md](README.md)です。
- 資料の分類と更新規則は[DOCUMENTATION_POLICY.md](DOCUMENTATION_POLICY.md)が正本です。
- 機能別の資料は、要件、設計、テスト計画、検証報告、runbook、引継ぎを個別に持つ場合があります。
- 日付付きの設計・検証記録は過去の証拠です。明示的に現行資料へ昇格しない限り、現在の状態として扱いません。

## 生成する一覧

ファイル一覧、テスト数、モデル数、現在のcommitは変わりやすい値です。この資料へ手で写さず、固定したcommitから生成し、hashとともに保存してください。
