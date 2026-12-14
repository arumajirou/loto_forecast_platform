# 詳細設計書

> 公開用編集版 v4.1：設計本文を維持し、非公開識別情報・実機証跡・旧進捗を除外または参照化した。最新状態は [CURRENT_STATUS.md](CURRENT_STATUS.md) を参照。

文書ID LOTO-DD-041 / PROPOSED / 2026-11-28
以下の型・コマンドは設計契約。既存の実装名・署名を調査し、同等の機能があれば再利用する。未実装のインターフェースを実行済みとしない。

## 1. モジュール・移行設計

| 統合元 | 統合先（既存） | 変更方針 |
|---|---|---|
| config.py | data/lotteries.py | 旧LotterySpec、list、ALL、例外、数値文字列、必須値、位置引数をshimで保持 |
| http_client.py | data/fetcher.py, robots.py | 既存HTTP制御、リトライ、Hashを委譲 |
| parser.py | data/parser.py | encoding、列名、先頭ゼロ、日付、不正値を比較 |
| features.py | features/legacy.py, pipeline.py | 一括concat最適化保持、列順/dtype/欠損/値を比較 |
| pipeline.py | data/integrated.py | 旧CSVレイアウト・BOM・summaryをadapterで維持 |
| 旧CLI | cli.py/entrypoints.py | pyproject entrypoint追加、wheel install確認 |
| harness_lab | src/loto/harness | 既存policy/router/engine/loop/context/leases/evalを拡張 |
旧APIはsrc/loto_life_features/に薄い委譲層を設ける。既存アルゴリズムをコピーしない。U02候補は同層とtests/data/test_life_compat_v41.pyを含む。適用状況は [CURRENT_STATUS.md](CURRENT_STATUS.md) を参照。

## 2. データ契約

正規キー K=(loto, unique_id, ts_type, ds)。null/duplicate禁止、1:1 joinは双方のキー集合照合、時刻順・timezoneを検証。raw観測のyは整数・合法値。diff1など変換系列の欠損は明示した仕様で管理。rawとdiff1を異なる値にした負対照を必須とする。
| 論理レコード | 必須情報 |
|---|---|
| RawArtifact | source URL, fetched_at, SHA256, parser revision, content type |
| Observation | K, y, event_time, available_at, ingested_at, source hash |
| Feature | K, feature_id/version, value, available_at, fit_cutoff, source hash |
| Dataset | dataset_id/hash, schema version, feature set, split/protocol hash |
| Forecast | run_id, K/target ds, origin, horizon, model/revision, prediction/PMF, hash |
| Evaluation | run_id, protocol hash, fold, seed, position, n, metric, evidence hash |
日時はtimezone-aware UTCで保存し表示JST。dsは観測のラベル、event_timeは抽選時刻、available_atは実利用可能時刻。日付のみのデータは保守的な公開時刻を規約化し、未確認値はunknownとして排除。available_at=draw_dateを無条件に使用しない。
既存PostgreSQLの対象データをまず読み取り専用で監査する。実テーブル名・監査値は非公開台帳で管理する。別名view/DDLの提案はdry-run、実DB変更は別承認。

## 3. FeatureとPIT処理

入力K・forecast_origin→feature registry→出所/利用時刻/fit範囲検証→キー内as-of（available_at<=origin）→欠損policy→dataset hash。
過去観測由来featureはevent_timeとavailable_at両方を判定。既知未来共変量はorigin時点で既知のものだけ許可。fit/scale/select/impute/retrieval indexはfold train内。ラベルtarget_hit_nextは入力列から除外。OOFは各予測の学習cutoff・model revision・target ds・available_atを保持。残差は結果公開後のみ利用。
Registry項目: feature_id, version, source, transform, fit_required, known_future, supported_games, dependencies, available_at_rule, leakage_tests, status。候補はy embedding(MOMENT/TS2Vec)、ds Fourier/Time2Vec、Catch22/TSFEL、FFT/Wavelet、lag/rolling/頻度/entropy、OOF PMF/残差、fold-local retrieval。ablation/負対照/未来変更不変性で採否。

## 4. ゲーム構造・確率契約

| ゲーム | 位置 | 合法値・制約 |
|---|---:|---|
| mini | 5 | 1〜31、昇順、重複なし |
| loto6 | 6 | 1〜43、昇順、重複なし |
| loto7 | 7 | 1〜37、昇順、重複なし |
| bingo5 | 8 | 区画j=0..7で5j+1〜5j+5、各区画1個 |
| numbers3 | 3 | 0〜9、桁順、重複可 |
| numbers4 | 4 | 0〜9、桁順、重複可 |
ボーナスは主目的変数から分離。Bingo5のfamily=select誤扱いを修復しgeometry、adapter、PMF、decoder、合法性、ベースラインを一貫させる。独立一様の仮定では5^8=390625通り、各位置Hit@±1最適0.6、全位置0.6^8。Numbers各桁0.3。ロト順序統計はP(X_i=k)=C(k-1,i-1) C(N-k,m-i)/C(N,m)。
PMFは有限・非負・shape適合・各位置質量1。未正規化重みは非負、有限、正の有限総和を検証後に正規化。logitsは別契約で安定softmax。周辺包含確率は単純な位置PMFとして扱わない。既存_normalize_probabilitiesによる負値clip/全ゼロ一様化を明示的fallbackまたは拒否へ改める。fallbackは失敗証跡を残しモデル性能認証から分離。
デコーダーは期待Hit@±1最大化、同点は期待MSE等の事前固定規約。ロトでは合法昇順制約を満たす最適化。Bingo5は(8,5)位置別PMFを内部契約候補、既存adapter変換を検証。

## 5. モデル・評価設計

Adapter契約案: describe/capabilities, load, fit(train), predict(origin,horizon,known_covariates), unload, health。単変量、past/known-future対応、quantile/PMF/point、runtime/device、revision/weights hash、ライセンス、依存lockをregistry化。
認証段階: discovered→metadata verified→import→load→inference→training（該当時）→tool/pipeline→unload/VRAM確認→評価。非対応はBLOCKED/N/A承認。既存Chronos/TimesFM/Moirai/Timer/TiRex/Toto、NF/MLForecast/StatsForecast等を先に回帰確認。Timestral/t0-gamma/TimesFM3/TabICLv2/TabPFN-TS新版は調査候補のみ、公式revision/license/互換性再確認。
時間順Train/Validation/Holdout/Prospective。内側foldで選択、外側foldで比較。Holdoutは凍結、既使用分は独立と呼ばない。予測sealは結果前にcanonical JSON/sha256を信頼できる時刻証跡へ固定。Hit@±1=mean(|y-pred|<=1)、MAE/MSE/RMSE、位置別、全位置同時、Random/固定/平均/中央値/頻度/理論基準/既存champion。複数seed、draw/block単位CI、paired比較、多重比較補正。確率指標RPS/Brier/logloss、区間coverageは別指標。

## 6. ハーネス詳細

Task DAGのノード: task_id, phase, dependencies, acceptance_ids, input schema, policy revision, expected HEAD, resources, deadline, retry, output schema, test IDs, evidence refs。状態遷移 PENDING→RUNNING→TEST/MEASURE→JUDGE→ACCEPT/ROLLBACK、失敗はFAILED/BLOCKED。明示ok=trueと適切なstatusを要求し、測定失敗/欠落ならaccept禁止。独立Judgeはコード変更権限なし、実行担当と異なる評価コンテキスト、証跡Hash照合。
実行器: argv allowlist（shell文字列禁止が既定）、cwd隔離、環境allowlist、ネットワーク既定拒否、timeoutでプロセスグループ回収、CPU8/GPU1/writer1、ログredaction、disk/time予算。memoryはshell不可、gatewayは書込不可。修復5、skill3、transient retry2、session120分、全体修復上限20、研究cycle12実験。GPU時間/有料APIは別予算承認。
Checkpoint: run/task/issue/PR、repo/base/head、state_version、last command/rc、test IDs、artifact hashes、next action、blockers、updated_at。atomic write+lock、append-only events、outbox/retry/idempotency、expected HEAD、読み戻し。rollbackは隔離worktreeの差分を撤回、失敗証跡は残す。別LLM新規sessionからGitHubのみで再開認証。

## 7. GPU・監視・研究資産

GPU lease取得→管理対象LLMの状態記録→承認済みunload→VRAM確認→学習/推論→finallyで管理対象だけrestore+health→lease解放。既存モデルKEEP。実行前後GPU状態、model revision、VRAM、温度、電力、CPU fallback記録。LLM benchmarkはcontext/prompt/output tokens/quantization/runtime/batch/ubatch/threads/TTFT/TPS/P50/P95、cold/warm分離。
JSONL minimum: run_id, task_id, ts, phase, event, status, exit_code, duration_ms, revision, evidence hash。MLflow/PG/DuckDB、OTel traces、Prometheus/Grafana、Loki/Tempoを段階採用。高cardinality run_idはmetrics labelに入れない。
過去実験CSV・モデル候補・JSON解析失敗の実数は非公開監査台帳で管理する。walk queue永続化、parser failure分類、SHA dedupe、identity/lineage復元、lossと予測性能分離。来歴不足LEGACY_UNVERIFIED。大規模重み/生データはローカル、承認済み集計のみPrivate同期。
