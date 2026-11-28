# LOTO 統合プラットフォーム設計資料 v4.1

正式開発先: [loto_forecast_platform](https://github.com/arumajirou/loto_forecast_platform)

本ディレクトリは公開用設計資料。既存の予測本体を基盤とし、データ・特徴量機能とハーネスの不足機能を差分統合する。実装済み・検証済み・設計案を区別する。

| 資料 | 内容 |
|---|---|
| [BASIC_DESIGN.md](BASIC_DESIGN.md) | 要件・基本設計 |
| [DETAILED_DESIGN.md](DETAILED_DESIGN.md) | モジュール・データ・評価・実行契約 |
| [IMPLEMENTATION_PLAN.md](IMPLEMENTATION_PLAN.md) | U01–U12 WBS・依存 |
| [TEST_PLAN.md](TEST_PLAN.md) | テスト・受入・運用 |
| [CURRENT_STATUS.md](CURRENT_STATUS.md) | 最新確認状況と残作業 |
| [CHANGELOG.md](CHANGELOG.md) | 変更履歴 |
| [ARTIFACT_MANIFEST.json](ARTIFACT_MANIFEST.json) | 資料一覧・Hash・来歴区分 |
| [SHA256SUMS](SHA256SUMS) | 8ファイルの整合性検証 |

## 参照順序

基本設計 → 詳細設計 → 実装計画 → テスト計画 → 最新状態。既存48受入条件を置換しない。実際のコードを正式開発先へ統合することが目的であり、資料の登録を機能完成と扱わない。

公開用編集版ではローカル絶対パス、非公開の研究資産識別情報・監査数値、内部証跡を除外した。原本は変更していない。

`cd docs/unified-platform && sha256sum -c SHA256SUMS` で照合できる（Linux）。

本資料の登録は資料専用ブランチのみ。本番Workflow、main、Runner設定、DB、GPU、ソースコードの変更を伴わない。
