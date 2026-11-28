# 要件定義書・基本設計書

> 公開用編集版 v4.1：設計本文を維持し、非公開識別情報・実機証跡・旧進捗を除外または参照化した。最新状態は [CURRENT_STATUS.md](CURRENT_STATUS.md) を参照。

文書ID: LOTO-BD-041 / 2026-11-28 JST / PROPOSED（設計案）
正式開発先: [loto_forecast_platform](https://github.com/arumajirou/loto_forecast_platform)
本書はv1.0〜v4.0の決定を集約した改訂案。既存Q01〜Q12、48受入条件、G00〜G15および追加G17〜G26を維持し、原本を置換しない。

## 1. 目的・範囲

既存forecastを基盤にlife_feature_pipelineとharness_labを差分統合し、全6ゲームをデータ取得から学習、予測、評価、監視、研究継続まで単一プロジェクトで扱う。既存機能を保全し、重複実装を避ける。研究の目的は再現可能な予測性能評価であり、公平な抽選で有用な信号が存在する保証はない。Hit@±1 90%は研究目標のみ。
対象: mini/loto6/loto7/bingo5/numbers3/numbers4。単変量または外生変数付き単変量のみ。多変量同時予測は対象外。モデル重み・DB・研究データの削除や変更、Driver/CUDA変更、無断公開は対象外。

## 2. 現行・目標構成

| 資産 | 現行の役割 | 目標 |
|---|---|---|
| forecast | Publicの予測本体 | 唯一の正式開発先 |
| life_feature_pipeline | Privateデータ・特徴量 | 既存core再利用＋互換shim |
| harness_lab | 独立ハーネス | 内蔵ハーネスに不足機能を統合 |
| 既存監査資料 | パッチ・監査原本 | 読み取り参照、通常開発先にしない |
| 非公開証跡領域 | 研究証跡 | 検査済み集計のみ同期 |
既存mainを直接変更せず、隔離worktree→レビュー→承認済み統合ブランチ→Draft PR→最終CI→別承認merge。

## 3. 機能要件

| ID | 要件 | 実装系統 |
|---|---|---|
| FR01 | 6ゲームの取得・正規化、既存出力互換 | U02 |
| FR02 | 旧import/CLI/設定/CSV/Dataset互換 | U02 |
| FR03 | DAG、権限、実行予算、自己修復、独立Judge | U03/U09 |
| FR04 | 正しいゲーム構造、PMF、合法デコード | U04 |
| FR05 | 複合キー・PIT・来歴・読み取りDB監査 | U05 |
| FR06 | 過去実験・重み・失敗結果の再利用 | U05 |
| FR07 | y/ds embedding、lag/rolling、OOF、外生変数 | U06 |
| FR08 | モデル登録、隔離runtime、実行・性能認証 | U07 |
| FR09 | 共通学習/予測/評価CLI、スケジュール | U08 |
| FR10 | JSONL、MLflow、OTel、監視、メール通知 | U10 |
| FR11 | GitHub正本、別LLM再開、独立受入 | U11/U12 |
| FR12 | 再帰的論文・OSS探索と検証台帳 | U03/U07/U09 |
これらは設計上の追跡IDであり、既存48項目を置き換えない。

## 4. 非機能要件

CPU独立8並列、GPU排他1、worktree writer1。uv lock固定、既存Python 3.11以上3.14未満の契約を維持（実際の対応版を検証）。system Pythonにpip installしない。独立環境は依存競合時のみ。新規コードcoverage目標90%、重要ハーネス95%、例外は承認と理由。長時間処理はtmux/systemd user、exitcode・ログ・Run ID・再開。秘密情報はログに含めない。GPU/DB実機なしでは認証しない。

## 5. 論理アーキテクチャ

Raw取得 → Canonical正規化 → Feature/Availability Registry → Dataset/Split → Forecast Adapter → PMF/Decoder → Evaluation → Promotion/Operations。
横断層: Harness（Policy → DAG → Executor → Judge → Checkpoint）、Research Registry、Observability、GitHub同期。
既存の src/loto/data、features、feature_availability、models、probabilistic、evaluation、runtime、harness、research_sources、telemetry、orchestration を優先。旧namespace src/loto_life_features は薄い委譲層。新しい別エンジンを増設しない。
PostgreSQL=正規データ・メタ、Parquet=不変snapshot、DuckDB=読み取り分析、MLflow=実験管理。ログ/重み/データはGitへ格納しない。

## 6. 実行・安全境界

Publicは承認済みコード・合成テストのみ。最終CPU CIは標準GitHub-hostedへ移行する案。Private GPU実行は専用ユーザー・固定SHA・権限分離・ネットワーク/DB制限・GPU leaseを満たした後。現時点はActions無効化済みとの実機証跡、古いRun 32219425864はqueued/jobs0・通常/強制キャンセル409。恒久安全性BLOCKED。再有効化・Runner再登録・本番workflow変更は別承認。監査用repoへ実装を集積し続けない。新規private由来コードのPublic公開は個別審査。

## 7. 画面・外部インターフェース

第一UIは既存CLI。既存lotoコマンド維持、旧loto-life-features inspect/fetch/parse/features/run-all互換を追加。実験/研究/実行状態は既存MLflow UI、Grafana、Prometheusを優先。health、port、実画面スクリーンショットを認証証拠とする。運用通知はメールのみ。既存サービスの再起動ループは原因調査後に修復。

## 8. 基準点・現状

Forecast BASE: 8af95b2be18280589cbbb13aa1fc32dfb793767c。統合元の固定revision、候補差分のHash、検証証跡は承認済みの非公開台帳で管理する。最新の実装・検証状況は [CURRENT_STATUS.md](CURRENT_STATUS.md) を参照。
出典: [固定forecast](https://github.com/arumajirou/loto_forecast_platform/tree/8af95b2be18280589cbbb13aa1fc32dfb793767c)、[公開ハーネス](https://github.com/arumajirou/loto_harness_lab)、[Issue 408](https://github.com/arumajirou/loto_forecast_platform/issues/408)。
