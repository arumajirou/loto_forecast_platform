# テスト計画・受入・運用設計

> 公開用編集版 v4.1：設計本文を維持し、非公開識別情報・実機証跡・旧進捗を除外または参照化した。最新状態は [CURRENT_STATUS.md](CURRENT_STATUS.md) を参照。

文書ID LOTO-QA-041 / PROPOSED / 2026-11-28
本書の検査IDは実装チーム用。元のACCEPTANCE_CRITERIA.yaml 48項目とG17〜G26の全文は今回再取得できていないため、独自の48項目を捏造せず原本照合を必須とする。正式受入0/48を維持。

## 1. 品質ゲート

G00 preflight、G01 spec、G02 static、G03 unit、G04 contract、G05 integration、G06 E2E、G07 regression、G08 data/leakage、G09 evaluation、G10 runtime、G11 security、G12 independent review、G13 artifact、G14 final CI、G15 acceptance。G17〜G26継続開発の追加ゲートは既存原本に照合。N/Aは独立承認。必須未検証なら全体VERIFIED禁止。

## 2. テストマトリクス

| ID | 対象 | 合格条件 | 証拠 |
|---|---|---|---|
| T01 | U01 candidate | 固定Hash、34パス、元tree不変 | diff/blob/HEAD |
| T02 | config API | 6ゲーム、旧例外/型/値/既定パス | pytest golden |
| T03 | parser | UTF8/BOM/CP932、先頭zero、日付、欠損/重複/不正 | old vs new fixture |
| T04 | features | 値、列順、dtype、null、rolling window | frame比較 |
| T05 | CLI/packaging | wheel install、旧5 commands、help、flags、output | subprocess exit/JSON |
| T06 | DB key/PIT | 異ゲーム/ts_type混入0、available_at境界 | read-only SQL/fixture |
| T07 | leakage | target禁止、future perturb、prefix invariance、train-only | negative controls |
| T08 | Bingo5 | 390625合法、範囲/非法拒否、理論0.6/0.6^8 | exhaustive tests |
| T09 | PMF | negative/NaN/inf/zero/overflow/shape拒否、valid weight正常 | unit+caller |
| T10 | model | import/load/fit/predict/unload、VRAM解放 | runtime logs |
| T11 | forecast | baseline/seed/fold/holdout/prospective seal | protocol+metrics |
| T12 | harness | timeout、child kill、retry上限、lease、rollback失敗、Judge独立 | fault tests |
| T13 | continuation | 異LLM新規sessionからremoteだけでresume | 実session証跡 |
| T14 | observability | JSONL/metrics/traces、health/port/UI、通知sink | logs/screenshot |
| T15 | security | secret/dependency/permission/runner isolation | Gitleaks等 |
| T16 | delivery | 承認Hashのみ、remote readback、最終CI | commit/PR/run |
新規変更ごとに対象Ruff、mypy、pytest、smoke。最終に全対象pytest/coverage、依存監査、秘密情報、統合、実機、CI。テスト数を受入項目数と混同しない。

## 3. 実験・データ検証手順

split protocol hashを固定→train内fit→rolling OOF→validationで選択→凍結holdout→prospective事前seal→結果公開後採点。Hit@±1/MAE/MSE/RMSE、位置別・全位置率、Random/固定/平均/中央値/頻度/理論/既存champion。seed複数、draw単位paired CI、多重比較補正。公平抽選に対する改善は検証されなければ主張しない。旧性能は同一評価条件を証明できない限り比較から隔離。予測値hashは自作時刻だけで事前固定の証明としない。

## 4. 運用Runbook

開始: git status/branch/remote/HEAD、承認 scope、lock、ディスク、python/uv、対象機能、GPU/DBの要否。ローカル実行は絶対パス、umask077、timeout、tee、EXIT trap、exitcode、SHA256SUMS、Enter待ち。長時間はtmux/systemd user。失敗時は新Run ID、原因と最小再試験。元worktreeのstatus比較は内容一致の完全証明ではないため必要時tracked/untracked hashも比較。
GPUは承認後だけleaseを取得、管理対象LLMのみunload/restore、health/VRAM確認。DB read-only transaction、statement_timeout、最小権限、変更は別承認。
停止・復旧: checkpointから再開、期限/予算/権限違反で停止、未承認ならBLOCKED。公開反映は固定SHA、許可パス、secret、caller、Runner安全性、明示承認。Actions再有効化は恒久分離認証と別承認まで禁止。

## 5. U02-PREFLIGHT障害時の対応

PREFLIGHT直後に失敗した場合、Python実行権限、スクリプト存在・Hash、worktree存在を個別表示し、欠けたものだけ復旧する。既存venvを無断変更しない。過去の実機パス・ログ・Run IDは非公開管理とし、現在の状態は [CURRENT_STATUS.md](CURRENT_STATUS.md) を参照。
U02 launcherの改善: preflightを全項目明示、flock失敗も記録、候補/BASE/branch検査、変更許可リスト、mypy follow-imports=silentの範囲を明記。gitleaks NOT_RUNを公開PASSにしない。exit trapのrun.log hashは出力完了後に生成し、hash自己不整合を避ける。

## 6. 証跡と資料体系

README、REQUIREMENTS、SPECIFICATION、ARCHITECTURE、BASIC_DESIGN、DETAILED_DESIGN、IMPLEMENTATION_PLAN、TEST_PLAN、VERIFICATION_REPORT、CHANGELOG、HANDOFF、RUNBOOK、ARTIFACT_MANIFEST、SHA256SUMS。GitHub正本には承認済み公開向け資料のみ。Privateの生ログ・データ・研究結果は別領域。ZIPはバックアップ/オフライン復旧に限定。
各証跡: task/run IDs、commit/tree、dataset/protocol/model hash、検査コマンド/exitcode、JUnit、環境lock、日時、残課題、独立判定。Hash一致は真正性・仕様適合・性能を単独で証明しない。
検証状況は [CURRENT_STATUS.md](CURRENT_STATUS.md) を参照。本書は検査設計であり、新規実行の証明ではない。
