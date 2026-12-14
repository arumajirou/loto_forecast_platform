# 実装計画書・WBS

> 公開用編集版 v4.1：設計本文を維持し、非公開識別情報・実機証跡・旧進捗を除外または参照化した。最新状態は [CURRENT_STATUS.md](CURRENT_STATUS.md) を参照。

文書ID LOTO-IP-041 / PROPOSED / 2026-11-28
正式開発先は既存loto_forecast_platform。実ソースと動作する機能を成果とし、監査資料だけでは完了扱いしない。工程U01〜U12は既存P00〜P11を維持した実行順。工数・期日は未見積のため捏造しない。

## 1. WBSと依存関係

| Task | 対応Phase | 依存 | 実装と成果 | 完了条件 |
|---|---|---|---|---|
| U01 | P03/P04 | P00固定BASE | 検証済み34ファイル本体適用 | 34パス・blob照合、元worktree保護 |
| U02 | P05 | U01 | 旧API/CLI/CSV/Features shim | 6ゲーム旧版golden parity、wheel CLI |
| U03 | P03/P04 | U01 | harness_lab差分、policy/DAG/実行器 | timeout/lease/独立Judge/resume実測 |
| U04 | P08 | U01,U02 | Bingo5 geometry・PMF・adapter | 全合法組合せ、呼出元回帰 |
| U05 | P06 | U02 | DB/PIT、既存研究資産 | read-only監査、full key、来歴 |
| U06 | P07 | U05,U04 | y/ds embedding、OOF、外生変数 | registry/ablation/負対照 |
| U07 | P08 | U04,U05 | 新規・既存モデルruntime | 実ロード/推論/評価/解放 |
| U08 | P08 | U02,U03,U04,U05,U06,U07 | 統一CLI/実行パイプライン | 6ゲームE2E |
| U09 | P04/P11 | U03,U08 | bounded repair/研究最適化 | fault injection・採否/rollback |
| U10 | P09 | U03 | 監視/ログ/UI/通知 | health・画面・復旧 |
| U11 | P10 | U08,U09,U10 | 統合検証、独立レビュー | 48項目証跡、未達明記 |
| U12 | P10/P11 | U11,公開安全ゲート | 承認済みremote branch/PR/最終CI | 固定SHA読み戻し、別LLM再開、merge別承認 |
U03/U05調査、U04/U10設計、研究調査は独立並行可。GPU実行/本番DB/公開操作は承認待ち。U12は最終統合のゲートであり、承認済み個別commitの早期remote反映を妨げない。

## 2. 最初の実装スプリント（U01/U02）

U01: 固定BASEの隔離worktreeで承認済み候補Hash照合、git apply --index --check、適用済みならpostimage確認。新規worktreeを乱造しない。元dirty作業は保護。既存170件は同じバイトなら再実行不要。
U02-01: preflightのPython実行ファイル、統合スクリプト、worktree、固定Hashを個別検証する。最新状態は [CURRENT_STATUS.md](CURRENT_STATUS.md) を参照。原因不明のまま再実行しない。
U02-02: 新規shim適用・parser最小修復・pyproject entrypoint、既存coreを保持。書込前/後hash・変更許可リスト・途中失敗時rollback。依存追加が必要なら既存lockを再解決せず理由と互換性を確認。
U02-03: 旧実装と独立golden fixtureの6ゲーム比較。shim→coreの自己比較のみでは旧版互換を証明しない。旧CSVのBOM/列順/dtype/日付/欠損/先頭ゼロ/bonus/例外/CLI flags/return contractsを比較。fetchはmock HTTP、DBは合成/一時DB（承認後）。
U02-04: 対象Ruff/format/mypy/pytest、wheel installと実entrypoint smoke、lock check、Gitleaks。元候補34ファイルと新規差分を別commitにする。変更後の公開承認対象Hashは別管理。

## 3. ハーネス・評価・特徴量スプリント

U03: 内蔵54ファイルと独立harness_labを責務/関数/依存/テストで照合。F004 timeout、F005 env、F006 GPU semaphore、F007保護設定を優先。gateway/memory権限、分散lease、Windows/WSL、別LLM再開を検証。研究探索・grader・telemetryは既存拡張。
U04: geometry修復の影響範囲をgit grep。Bingo5全390625組の合法性と理論値、PMF入力負対照、全adapterとbaseline回帰。既存PR395と競合回避。
U05: PostgreSQL read-only、availability/causal view監査、legacy queueのJSON失敗形式分類、過去実験CSVの来歴/dedupe。承認済み非公開領域が利用可能であることを確認してから同期。モデル重み保全。
U06: feature registry、y/ds embedding、統計、OOF残差、retrieval、covariate stress、負対照とablation。U07: 既存モデルの認証欠落を先に補う。新規候補を小型から採用、ライセンスとrevisionを固定し実測。U08: 統一CLI/既存loto command統合。U09/U10: 既存実装を優先しbounded improvementと監視復旧。

## 4. 研究計画 R00–R07

R00 inventory、R01 discovery（arXiv/OpenReview/学会/OpenAlex/Crossref/GitHub/HF）、R02 source/license/revision/contamination検証、R03 DB/評価/ハーネス基盤、R04 小型TSFMからsmoke、R05 feature ablation、R06 nested rolling evaluation、R07 independent judgement。引用/被引用/著者/repo/model/dependency graphの深さ3、60資料/cycle、12実験/cycle、cursor・visited・失敗・却下理由を保存。候補一覧は性能認証と区別。既存Issue #278 #269 #339 #340 #341 #342 #375、PR #395、CONT-01 #408を重複作成せず参照。

## 5. Git・進捗・リリース

通常の作業先はforecast本体の隔離worktree。開始終了git status/branch/remote/diff、commit SHAと証跡、writer1。既存34ファイルの公開承認は指定Hashに限定。U02以降の新規差分・Private由来コードは公開審査。Public Actions停止維持、残存RunはSupportへ分離、設定の恒久移行別承認。push/PR前にcaller compatibilityとRunner safetyを満たす。merge/main直接push/force禁止。
Task台帳に実装状態と検証状態と配送状態を別列で保存。PENDING/EXECUTED/PARTIALLY_VERIFIED/VERIFIED/BLOCKED/FAILEDを証跡から判定。KPIは [CURRENT_STATUS.md](CURRENT_STATUS.md) で管理する。正式受入率、着手率、配送率、テスト成功率を分離する。工数ベース進捗は見積確定後。毎Taskでcommit/変更パス/テスト/Hash/次の行動/Blockerを記録。

## 6. 主要リスク・対策

| リスク | 対策 |
|---|---|
| ハーネスや配送だけの開発停滞 | U02/U04の実装成果を優先、インフラ課題分離 |
| 旧APIの自己比較 | 独立した固定旧版golden、入出力契約比較 |
| データリーク | available_at、複合キー、fold-local、負対照 |
| 不正PMFが隠れる | 正規化前検証、fallback分離 |
| 既存モデル破壊 | KEEP、依存隔離、実機回帰、承認 |
| Public漏洩 | 公開allowlist、Gitleaks、Private由来審査 |
| Runner侵害 | Actions停止維持、Hosted CPU/Private GPU分離 |
| LLMセッション喪失 | GitHub checkpoint/readback、実別LLM再開 |
| 再現不能な過去成績 | LEGACY_UNVERIFIED、来歴復元、再認証 |
設計変更はADR、影響範囲、受入基準、rollbackと承認を記録する。
