# 最新研究の追加実装計画とSDD/TDD開発体系（ローカルLLM実装向け）

作成日: 2026-12-21

> 計画時点の記録です。確定した要件は [requirements.md](../requirements.md)、日程は [schedule.yaml](../pm/schedule.yaml) を正とします。本文中の spec 番号・パス（例 `specs/012-chronos3-adapter/`）は計画時の例で、実際の Chronos-3 の spec は `specs/006-chronos3-provider/` です。

## 結論サマリ

今回の追加実装は、2026年9〜12月に公開された時系列基盤モデル4系統（Chronos-3、TimesFM-3.0、Timestral、Toto-2.0）と表形式基盤モデル3系統（TabPFN-3.5、Kumo-Tabular、Google TabFM）を、既存ハーネスの「アダプタ追加」として段階投入するのが最も費用対効果が高いです。いずれもRTX 5070 Ti（16GB）で推論可能な規模の版があります。

開発の進め方は、Claude（強いモデル）が仕様とテストを書き、ローカルLLM（Qwen3.6-27B / Qwen3-Coder-30B-A3B、opencode経由）は「1タスク＝1〜3ファイル、失敗テストを通すだけ」の小さなタスクカードを実装する分担にします。成功率を決めるのはモデル性能より、タスクの小ささ・テストという機械判定・コンテキストパックの3点です。

SkillはopencodeとClaude Codeの両方が同じ `SKILL.md` 形式を読むため、リポジトリの `.claude/skills/`（または `.agents/skills/`）に一本化すれば、両者が同じ手順で動けます。

- 最優先（P0）: Chronos-3、TimesFM-3.0、Timestral-209M、TabPFN-3.5、Kumo-Tabular のアダプタ追加と、検索型予測（RAF）の有効性ゲート
- 開発体系: OpenSpec 形式の仕様差分 ＋ superpowers のTDD/検証Skill ＋ 本プロジェクト専用Skill 8本
- 自律研究: autoresearch 型の「固定評価・1ファイル編集・保持/破棄」ループを、既存の独立Judgeと証跡契約の内側で回す
- 注意: 公正な抽選が独立なら、どのモデルでもHit@±1は理論ベースラインを持続的には超えません。追加の目的は「予測可能性の検証精度を上げること」と位置づけます

## 前提と現状

設計の前提は、2026-12-21 時点のインベントリ、`arumajirou/loto_forecast_platform` の main（cfdc82c）と `feat/llm-benchmark-harness-v1` ブランチ、過去の研究ログ（第69回まで）から確認したものです。

| 項目 | 現状 | 設計への影響 |
| --- | --- | --- |
| GPU | RTX 5070 Ti 16GB × 1 | 推論は1.5Bクラスまで。ローカルLLMと予測モデルは同時常駐できないため、GPUリース（既存の GPU\_EXCLUSIVE\_SUPERVISOR）で時分割する |
| Python | 3.14 系（venv は3.13も混在） | 新モデルは専用 venv（例 `.venv-chronos3`）で隔離し、本体の依存を汚さない |
| 導入済みTSFM | Chronos-2 / Bolt / T5、TimesFM、TiRex、TabPFN-TS、uni2ts（Moirai）、xLSTM、AutoGluon | 新モデルは既存アダプタの「型」を流用できる（Chronos-3 は Chronos-2 の差分実装） |
| 統合ライブラリ | NeuralForecast、StatsForecast、MLForecast、Darts、sktime、GluonTS、Merlion、LightGBM/CatBoost | ライブラリ追加より、基盤モデル追加と評価ゲートの方が新規性が高い |
| ローカルLLM | Qwen3.6-27B、Qwen3.6-35B-A3B、Qwen3-Coder-30B-A3B（LM Studio / llama.cpp、opencode） | 文脈長と推論力が限られるため、タスク粒度とテストでの機械判定が成功率を左右する |
| 開発規約 | AGENTS.md v4.8（remote-first、修復上限5回、ステータス7種、独立Judge） | 新しい規約は作らず、この規約にSDD/TDDの成果物を接続する |
| 既存仕様置き場 | `specs/`（001-full-coverage、004-tsfm-revision-pins など）、`docs/`（152ファイル） | 新規仕様も `specs/NNN-*/` に置き、番号体系を継続する |

評価の前提も既存規約を引き継ぎます。主指標は Hit@±1、補助に MAE/MSE/RMSE。時系列順の Train/Validation/Holdout/Prospective 分割、Train内でのfit/HPO、OOF、負対照、結果判明前の予測ハッシュ固定を必須とします。

## 追加実装の要件定義

候補は Hugging Face の3つのタスク一覧（time-series-forecasting / tabular-classification / tabular-regression）を2026-12-21にトレンド順で取得し、既存導入済みのものを除いて選びました。優先度は「16GBで動く・ライセンスが研究利用可・既存アダプタを流用できる・Forecastの単変量＋外生変数制約に合う」の4条件で付けています。

### 2.1 時系列基盤モデル（FR-TS）

| ID | 対象 | 公開 | 規模 | ライセンス | 要点 | 優先度 |
| --- | --- | --- | --- | --- | --- | --- |
| FR-TS-01 | [amazon/chronos-3](https://huggingface.co/amazon/chronos-3-base)（tiny〜large） | 2026-12 | 25M〜1.5B | Apache-2.0 | 103分位出力、文脈長32,768、共変量対応。`chronos-forecasting>=3.0`。分位点から整数PMFを作りやすい | P0 |
| FR-TS-02 | [google/timesfm-3.0-pytorch](https://huggingface.co/google/timesfm-3.0-pytorch) | 2026-11 | 331M | 非商用（other） | GIFT-Eval上位。既存 TimesFM-2.x アダプタの更新で入る | P0 |
| FR-TS-03 | [mistralai/Timestral-209M](https://huggingface.co/mistralai/Timestral-209M)（5M〜209M） | 2026-10 | 5M〜209M | 修正MIT | 記事比較でGIFT-Eval CRPS最良（0.446）。系列間注意あり | P0 |
| FR-TS-04 | [Datadog/Toto-2.0](https://huggingface.co/Datadog/Toto-2.0-2.5B) | 2026-06 | 22M〜2.5B | Apache-2.0 | 22M版が既定推奨。2.5Bは16GBでは要量子化 | P1 |
| FR-TS-05 | t0-gamma（The Forecasting Company） | 2026 | 256M | Apache-2.0 | 共変量の役割ラベル付き。HF上のIDとrevisionは未確認 | P1 |
| FR-TS-06 | TiRex-2 | 2026 | 未確認 | 未確認 | 既存TiRexの後継。xLSTM系で長文脈に強い | P1 |
| FR-TS-07 | [h2oai/timeh2o-v1](https://huggingface.co/h2oai/timeh2o-v1) | 2026-12 | 109M | other（gated） | 利用申請が必要 | P2 |
| FR-TS-08 | [ibm-granite FlowState-r1](https://huggingface.co/ibm-granite/granite-timeseries-flowstate-r1) | 2026-04 | 小型 | Apache-2.0 | SSM系、サンプリング周期に頑健 | P2 |
| FR-TS-09 | Kronos（NeoQuasar） | 2025 | 小型 | MIT | 金融OHLC専用で抽選系列とは前提が違う。比較対照のみ | P3 |

Chronos-3 の「テキストで予測を補正する」機能は、抽選にイベント情報がないためAWS Bedrock依存を持ち込む価値が低く、対象外とします。

### 2.2 表形式基盤モデル（FR-TAB）

特徴量化した抽選系列（ラグ、周期、エントロピー等）を入力にした分類（次回値のクラス）と回帰の両方で使います。

| ID | 対象 | 規模・上限 | ライセンス | 要点 | 優先度 |
| --- | --- | --- | --- | --- | --- |
| FR-TAB-01 | [Prior-Labs/tabpfn\_3\_5](https://huggingface.co/Prior-Labs/tabpfn_3_5) | 100万行・6,000特徴 | 研究・評価は可、商用不可 | TabArena Elo 1866（Thinking版1910）。既存 TabPFN-TS 経路で時系列にも使える | P0 |
| FR-TAB-02 | [nvidia/Kumo-Tabular](https://huggingface.co/nvidia/Kumo-Tabular) | 28M〜215M、文脈6万行・100列 | OpenMDW-1.1（商用可） | NVIDIA発表でTabArena 1位（Elo 1950）。分類は1パス10クラスまで | P0 |
| FR-TAB-03 | [google/tabfm-1.1.0](https://huggingface.co/google/tabfm-1.1.0-pytorch) | 未公表 | other | ゼロショット分類・回帰。Ensemble版あり | P1 |
| FR-TAB-04 | [LG-AI-Research/EXAONE-Tabular](https://huggingface.co/LG-AI-Research/EXAONE-Tabular) | 未公表 | other | 大規模データでOOMの報告あり。16GBで要検証 | P1 |
| FR-TAB-05 | TabICLv2 / TabDPT-Turbo | 中規模 | OSS | 比較用の軽量ベースライン | P2 |
| FR-TAB-06 | [nums-ai/causilo-1.5](https://huggingface.co/nums-ai/causilo-1.5) | 未確認 | other | 新着。論文（arXiv 2612.08668）の検証が先 | P3 |

### 2.3 手法・研究（FR-RES）

| ID | 対象 | 要点 | 優先度 |
| --- | --- | --- | --- |
| FR-RES-01 | 分位点→整数PMF変換の共通層 | 103分位（Chronos-3）や各TSFMの分位出力から、整数値ごとの確率とHit@±1最適な予測値を出す共通関数 | P0 |
| FR-RES-02 | 検索型予測（RAF/TS-RAG）＋有効性ゲート | 第69回研究の結論どおり「効かないときは止める」ゲート付きで実装。距離はHamming/JSD/Matrix Profileから開始 | P0 |
| FR-RES-03 | GIFT-Eval / fev-bench 互換の外部健全性チェック | 新アダプタが公開ベンチの1データセットで公表値付近を再現するかを確認し、実装バグとモデル不適合を切り分ける | P1 |
| FR-RES-04 | 合成乱数・シャッフル負対照の自動化 | 新モデル追加ごとに同じ負対照を自動実行し、乱数に対する「改善」を検出する | P0 |

### 2.4 共通の非機能要件（NFR）

- NFR-01: 各モデルは HF の revision（コミットSHA）を固定し、`specs/004-tsfm-revision-pins` の台帳に登録する
- NFR-02: ピークVRAM ≤ 14GB（2GBの余裕）。超える場合は量子化か小型版に切り替える
- NFR-03: ライセンス区分（商用可／研究のみ／gated）をモデルカタログに記録し、公開成果物への出力可否を判定する
- NFR-04: ランタイム認証（ロード・推論・shape・有限値・device・アンロード・GPU証跡）を AGENTS.md の定義どおり通す
- NFR-05: 1モデル1 venv。依存追加は uv.lock の差分としてレビューする

### 2.5 受入基準（全FR共通）

- 単体テスト: 固定seed・合成系列で、出力shape・有限値・分位点の単調性・PMFの総和=1を確認
- 統合テスト: 6ゲーム×既存の評価プロトコルでOOF予測を生成し、MLflowに記録
- 判定: 独立Judgeが理論ベースラインと負対照に対して評価。多重比較補正（Holm）後に有意でなければ「採用せず記録のみ」

## Skill調査とSkill駆動の運用

Skillは「外部の汎用Skill 4系統」と「本プロジェクト専用Skill 8本」の2層にし、置き場所をリポジトリの `.claude/skills/` に一本化します。opencode はこのパスを互換パスとして自動で読み込むため、Claude Code とローカルLLMが同じ手順書で動けます（[opencode Skills](https://opencode.ai/docs/skills)）。

### 3.1 外部Skill（採用するものだけ）

| 系統 | 採用するSkill | 使う工程 |
| --- | --- | --- |
| [obra/superpowers](https://github.com/obra/superpowers) | writing-plans、executing-plans、test-driven-development、systematic-debugging、verification-before-completion、requesting-code-review | 計画・TDD・完了前検証 |
| [Fission-AI/OpenSpec](https://github.com/Fission-AI/openspec) | opsx-propose、opsx-apply、opsx-archive（opencode用コマンドとSkillを自動生成） | 仕様差分の提案→実装→本仕様への統合 |
| [K-Dense scientific-agent-skills](https://github.com/K-Dense-AI/scientific-agent-skills) | literature-review、scientific-critical-thinking、experimental-design、statistical-analysis、peer-review | 研究調査・ファクトチェック・実験設計 |
| [Orchestra AI-Research-SKILLs](https://github.com/Orchestra-Research/AI-Research-SKILLs) | Autoresearch、ARA Rigor Reviewer、ARA Research Manager | 自律研究ループ・研究記録 |

導入前に各Skillの固定コミットSHA、ライセンス、スクリプトの有無を確認します。スクリプトを含むSkillはローカルLLMに自動実行させず、許可リスト方式にします。

### 3.2 本プロジェクト専用Skill（新規8本）

前回提案の25本は多すぎてローカルLLMの文脈を圧迫するため、実装工程に直結する8本に絞ります。

| Skill名 | 役割 | 主な利用者 |
| --- | --- | --- |
| forecast-model-intake | HFカードからライセンス・VRAM・revision・入出力仕様を抽出し、候補台帳に登録 | Claude |
| forecast-spec-writer | 要件→EARS形式の要求→受入テスト（Given/When/Then）を書く | Claude |
| forecast-task-splitter | 設計を「1〜3ファイル・200行以内」のタスクカードに分割し、依存DAGを作る | Claude |
| forecast-adapter-tdd | 既存アダプタを手本に、失敗テストを通すだけの実装を行う | ローカルLLM |
| forecast-evidence-recorder | Run ID・ハッシュ・終了コード・状態を台帳に追記する | 両方 |
| forecast-leakage-audit | 時系列分割・Train内fit・未来情報遮断を点検する | Claude / Judge |
| forecast-research-loop | autoresearch型の固定予算実験ループ（後述） | ローカルLLM |
| forecast-independent-judge | 理論ベースライン・負対照・多重比較で採否を判定する | Claude / 別モデル |

### 3.3 Skill駆動の振る舞い

このプロジェクトでは、依頼ごとに「どの工程か→どのSkillを使うか」を最初に宣言してから作業します。工程とSkillの対応は次のとおりです。

1. 研究候補の調査: literature-review → forecast-model-intake
2. 要件定義・設計: forecast-spec-writer → opsx-propose
3. 実装計画: writing-plans → forecast-task-splitter
4. 実装（ローカルLLM）: forecast-adapter-tdd（内部で test-driven-development）
5. 検証・判定: verification-before-completion → forecast-leakage-audit → forecast-independent-judge
6. 記録・統合: forecast-evidence-recorder → opsx-archive

この対応表と手順は、Claude 側でも使えるよう「forecast-sdd-orchestrator」Skillとして提案カードに出します。

## ローカルLLMの実装成功率を上げる資料の書き方

ローカルLLMに渡す資料は「読んで考える文書」ではなく「1回で実行できる指示票」にします。判断が必要な箇所はすべてClaude側（設計工程）で決め切り、ローカルLLMにはテストが落ちている状態と、触ってよいファイルだけを渡します。

### 4.1 7つの原則

1. 小さく切る: 1タスク＝1〜3ファイル、差分200行以内、渡す文脈は8kトークン以内を目安にする
2. 正解は機械で判定する: 完了条件は「このpytestコマンドが終了コード0」だけにし、文章での完了判断をさせない
3. テストは先に書き、触らせない: テストファイルは編集禁止パスに入れ、実行前後でハッシュを照合する
4. 手本を渡す: 似た既存実装（例: Chronos-2 アダプタ）を抜粋して渡し、「この形に合わせる」と書く
5. 曖昧語を使わない: 「適切に」「必要なら」を禁止し、関数シグネチャ・型・例外・ファイルパスを確定値で書く
6. 言語を分ける: 目的と背景は日本語でよいが、見出し・キー・シグネチャ・受入条件・コマンドは英語で固定する（コード側の語彙と一致させるため）
7. 試行回数を決める: 同一タスクの修復は最大5回（AGENTS.md準拠）。超えたら差分とログを添えてClaudeに戻す

### 4.2 タスクカードの形式

YAMLの前置き＋Markdown本文の1ファイルにします。ローカルLLMはこのファイルとコンテキストパックだけを読みます。

```markdown
---
id: T-0301
spec: specs/012-chronos3-adapter/requirements.md#REQ-003
status: EXECUTION_PENDING
depends_on: [T-0300]
allowed_paths:
  - src/loto/adapters/chronos3.py
forbidden_paths:
  - tests/**
  - uv.lock
max_repairs: 5
done_when: "uv run pytest tests/adapters/test_chronos3.py -q exits 0"
---
# Goal
Implement `Chronos3Adapter.predict_quantiles()` so the failing tests pass.

# Interface (do not change)
def predict_quantiles(self, y: np.ndarray, horizon: int, levels: Sequence[float]) -> np.ndarray:  # shape (horizon, len(levels))

# Reference implementation to imitate
src/loto/adapters/chronos2.py lines 40-118 (attached in context pack)

# Rules
- Do not edit tests. Do not add dependencies.
- Raise ValueError when y has NaN.

# Steps
1. Run the test command and read the failures.
2. Edit only allowed_paths.
3. Re-run until exit 0, max 5 repairs.
4. Report: changed files, test output tail, exit code.
```

### 4.3 コンテキストパック

タスクカードと一緒に渡す固定セットです。毎回同じ順序で並べると、ローカルLLMが迷いにくくなります。

| 順 | 中身 | 作り方 |
| --- | --- | --- |
| 1 | リポジトリ地図（関係するディレクトリだけ、50行以内） | `tree` を手で間引く |
| 2 | 編集対象ファイルの現状全文 | そのまま |
| 3 | 手本の既存実装の抜粋 | 行範囲を指定して抜粋 |
| 4 | 失敗しているテストの全文 | そのまま |
| 5 | 用語集（Hit@±1、PMF、OOF など10語以内） | 共通ファイルから再利用 |

### 4.4 要件の書き方（EARS）

要件は「〜の場合、システムは〜しなければならない」の定型で1文1要件にし、各要件に受入テストを1つ以上ひも付けます。

- REQ-003: WHEN the input series contains NaN, THE Chronos3Adapter SHALL raise ValueError.
- REQ-004: THE adapter SHALL return quantiles that are non-decreasing along the level axis.
- 対応テスト: `test_nan_input_raises`、`test_quantiles_monotonic`

## PM視点の必要資料一覧・構成・進捗/履歴管理

必要な資料は15種類で、うち4種類（要件定義書・詳細設計書・テスト仕様書・タスクカード）がローカルLLMの成功率を直接左右します。既存リポジトリに同等の資料があるものは新設せず、そこに追記します。

### 5.1 資料一覧

| # | 資料 | 目的 | 作成者 | 形式 | 置き場所（既存の対応） |
| --- | --- | --- | --- | --- | --- |
| 1 | プロジェクト憲章 | 目的・範囲・成功基準・禁止事項 | 人＋Claude | Markdown | AGENTS.md（既存。追記のみ） |
| 2 | 研究候補台帳 | 候補モデル・論文・採否理由 | Claude | YAML | `research/registry/candidates.yaml` |
| 3 | 要件定義書 | FR/NFR、EARS形式、受入基準 | Claude | Markdown | `specs/NNN-*/requirements.md` |
| 4 | 基本設計書 | 構成・データフロー・外部IF | Claude | Markdown | docs/ARCHITECTURE.md（既存）＋`specs/NNN-*/design.md` |
| 5 | 詳細設計書 | クラス・関数シグネチャ・例外・型 | Claude | Markdown＋スタブコード | docs/DETAILED\_DESIGN.md（既存）＋`specs/NNN-*/design.md` |
| 6 | ADR | 技術選定と不採用理由 | Claude | Markdown | docs/ADR（既存） |
| 7 | テスト計画書 | テストレベル、負対照、統計検定の方針 | Claude | Markdown | docs/EVALUATION\_PROTOCOL.md（既存） |
| 8 | テスト仕様書＋失敗テスト | Given/When/Thenと実際のpytest | Claude | Gherkin＋Python | docs/ACCEPTANCE\_TESTS.feature（既存）＋`tests/` |
| 9 | トレーサビリティ表 | 要件↔設計↔テスト↔タスクの対応 | 自動生成 | CSV | `specs/NNN-*/trace.csv` |
| 10 | WBS・工程管理表 | 工程・マイルストーン・ゲート | Claude | YAML＋GitHub Projects | `plans/roadmap.yaml` |
| 11 | 実装計画表 | タスクDAG・担当（Claude/ローカルLLM）・状態 | Claude | YAML | `specs/NNN-*/tasks.yaml` |
| 12 | タスクカード＋コンテキストパック | ローカルLLMへの指示票 | Claude | Markdown | `specs/NNN-*/tasks/T-xxxx.md` |
| 13 | リスク登録簿 | VRAM不足、ライセンス、リーク、予測不能性 | Claude | Markdown表 | `plans/risks.md` |
| 14 | 実行履歴台帳 | 試行ごとのRun ID・コマンド・終了コード・ハッシュ | 自動追記 | JSONL | `evidence/ledger.jsonl` |
| 15 | 進捗報告・引き継ぎ | 週次の状態、障害、次の作業 | Claude | Markdown | docs/CURRENT\_HANDOFF.md（既存） |

### 5.2 1機能あたりのフォルダ構成

```markdown
specs/012-chronos3-adapter/
  requirements.md   # EARS形式の要件と受入基準
  design.md         # 基本設計＋詳細設計（シグネチャ確定）
  test_plan.md      # テスト観点と負対照
  tasks.yaml        # タスクDAGと状態
  trace.csv         # 要件↔テスト↔タスク
  tasks/
    T-0300.md       # テスト作成（Claude）
    T-0301.md       # 実装（ローカルLLM）
  context/
    T-0301.pack.md  # コンテキストパック
```

OpenSpec を使う場合は、同じ中身を `openspec/changes/<feature>/`（proposal.md、design.md、tasks.md、specs/）に置き、完了時に本仕様へ統合します。どちらか一方に統一し、二重管理はしません。

### 5.3 進捗管理と履歴管理

- 状態は AGENTS.md の7種（PROPOSED → EXECUTION\_PENDING → EXECUTED → VERIFIED / PARTIALLY\_VERIFIED / BLOCKED / FAILED）をそのまま `tasks.yaml` の `status` に使う
- 状態を更新できるのは証跡があるときだけ。VERIFIED は独立Judgeの判定結果のハッシュが台帳にある場合のみ
- 履歴は git が正本。1タスク1コミット、コミットメッセージにタスクIDを入れる（例 `feat(T-0301): chronos3 quantile adapter`）
- 実行履歴は `evidence/ledger.jsonl` に1行1試行で追記し、失敗も消さない
- 週次で `tasks.yaml` を集計し、完了率・修復回数・ローカルLLMの初回成功率を進捗報告に載せる。初回成功率が低いタスク種別は、カードの書き方を見直す対象にする

## プロンプト集

プロンプトは工程ごとに7本です。P1〜P4とP6はClaude（または同等の強いモデル）に、P5とP7はローカルLLMに渡します。`{}` の部分だけを差し替えて使います。

### P1 要件定義（Claude）

```markdown
Skill: forecast-model-intake → forecast-spec-writer を使う。
対象: {モデル名 / HF ID}
1. HFカードと公式リポジトリから、ライセンス、パラメータ数、ピークVRAM見込み、入出力（単変量/共変量、分位点/サンプル）、推奨revisionを抽出し、出典URLを付ける。
2. 16GB GPU・研究用途・単変量＋外生変数の制約に照らして採否と優先度（P0〜P3）を判定する。
3. 採用なら specs/{NNN}-{slug}/requirements.md を作る。要件はEARS形式で1文1要件、各要件にREQ-ID、受入テスト名、測定方法を付ける。
4. 不明点は推測せず「未確認」と書き、確認方法を1行で添える。
```

### P2 基本設計・詳細設計（Claude）

```markdown
Skill: writing-plans を使う。
入力: specs/{NNN}-{slug}/requirements.md、docs/ARCHITECTURE.md、手本の既存アダプタ {path}
出力: specs/{NNN}-{slug}/design.md
- 基本設計: 構成図、データフロー、既存レジストリへの登録点、venv分離、GPUリース取得点
- 詳細設計: 新規/変更する全関数のシグネチャ（型付き）、例外、戻り値のshape、ログ項目
- 手本との差分を表にする（同じ所は「手本どおり」と書く）
- 判断が必要な点はADR案として別に列挙する。ローカルLLMが判断する余地を残さない。
```

### P3 タスク分割（Claude）

```markdown
Skill: forecast-task-splitter を使う。
入力: requirements.md と design.md
出力: tasks.yaml と tasks/T-xxxx.md、context/T-xxxx.pack.md
規則:
- 1タスク = 1〜3ファイル、差分200行以内、文脈8kトークン以内
- テスト作成タスク（担当Claude）を実装タスク（担当local-llm）の前に置く
- 各カードに allowed_paths / forbidden_paths / done_when（終了コードで判定できるコマンド）/ max_repairs: 5 を書く
- 依存関係をDAGで表し、循環があればエラーとして報告する
- trace.csv に REQ-ID ↔ テスト名 ↔ タスクID を出力する
```

### P4 失敗テストの作成（Claude）

```markdown
Skill: test-driven-development を使う。
タスク: {T-xxxx}（テスト作成）
- requirements.md の各REQに対応する pytest を書き、実装前に全て失敗すること（RED）を実行して確認する。
- 合成データと固定seedのみを使い、GPU不要の単体テストとGPU必須の統合テストにマーカーで分ける。
- テストファイルのSHA-256を tasks.yaml の test_hash に記録する（ローカルLLMの改変検出用）。
```

### P5 実装（ローカルLLM、opencode）

```markdown
You are an implementer. Load skill: forecast-adapter-tdd.
Read ONLY: specs/{NNN}/tasks/{T-xxxx}.md and specs/{NNN}/context/{T-xxxx}.pack.md
Rules:
- Edit only files listed in allowed_paths. Never edit tests or lock files.
- Do not add dependencies. Do not change public signatures.
- Loop: run done_when command -> read failures -> minimal fix. Max 5 repairs.
When finished, reply in this exact format:
STATUS: EXECUTED | BLOCKED
CHANGED_FILES: [...]
COMMAND: ...
EXIT_CODE: ...
TEST_TAIL: (last 20 lines)
BLOCKER: (only if BLOCKED, one paragraph)
```

### P6 レビューと判定（Claude または別モデル）

```markdown
Skill: verification-before-completion → forecast-leakage-audit → forecast-independent-judge を順に使う。
対象: {T-xxxx} の差分とローカルLLMの報告
1. done_when を自分で再実行し、報告の終了コードと一致するか確かめる。
2. テストファイルのハッシュが test_hash と一致するか確かめる。
3. 差分が allowed_paths の外に出ていないか確かめる。
4. 時系列分割・Train内fit・未来情報遮断を点検する。
5. 判定（VERIFIED / PARTIALLY_VERIFIED / FAILED）と根拠を ledger.jsonl に追記し、tasks.yaml の status を更新する。
```

### P7 進捗更新（ローカルLLMでも可）

```markdown
Load skill: forecast-evidence-recorder.
Read specs/*/tasks.yaml and evidence/ledger.jsonl (last 7 days).
Write docs/CURRENT_HANDOFF.md section "Weekly status {date}" with:
- counts by status, tasks moved this week, first-try pass rate of local-llm tasks
- blockers with task IDs, next 5 tasks in DAG order
Do not change any status yourself. Only summarize.
```

## ローカルLLM自律研究アーキテクチャ

推奨構成は、autoresearch の「評価は固定・編集は1ファイル・改善したら保持、しなければ破棄」ループを核にし、XScientist 型の探索グラフで全試行を記録し、採否はループの外にある独立Judgeが未使用Holdoutで決める形です。大きな自律研究フレームワークを丸ごと入れるより、既存ハーネスにこのループを足す方が、ローカルLLMの能力でも壊れにくくなります。

*Diagram: 改善が確認できた変更だけが残り、採否は別のJudgeが決める (自律研究ループ · 3工程、1ゲート、ループ外のJudge)*

研究計画 · Claude / Qwen3.6\
実装（1ファイル） · Qwen3-Coder\
実行 · 固定ハーネスで評価\
改善し、負対照は 不変か？\
探索台帳 · 全試行・失敗も記録\
独立Judge · 未使用Holdoutで判定\
採否を記録 · VERIFIED / FAILED\
いいえ：git revert で破棄\
はい：commit\
定期\
次の仮説

上段がローカルLLMで回る高速ループ、下段がループの外で採否を決める遅いループです。ゲートを通らなかった変更はその場で破棄されます。

### 7.1 調査した自律研究の仕組み

| 仕組み | 形 | 取り入れる点 | 確認状況 |
| --- | --- | --- | --- |
| [karpathy/autoresearch](https://github.com/karpathy/autoresearch) | 人が program.md を書き、エージェントが train.py だけを編集、5分固定で学習して指標が良ければ保持 | 固定予算・固定指標・1ファイル編集。小さいモデルでも回る | リポジトリを確認 |
| [XScientist](https://huggingface.co/papers/2607.12301) | manifest.json と探索グラフ（実験・修復・失敗・アブレーション）をgitのように管理 | 失敗も含めた試行の系譜と主張→証跡の紐付け | 論文を確認。大規模ベンチは未実施と著者自身が明記 |
| Orchestra Autoresearch / ARA Skill | 上記2つの考え方をSkill化したもの | Skillとしてそのまま載せ替えられる | 過去の調査ログで確認済み、今回は未再確認 |
| Microsoft RD-Agent、Sakana AI Scientist v2、Agent Laboratory | 仮説生成から実験・報告までを多段のエージェントで回す大型フレームワーク | 役割分担の考え方のみ。ローカルLLMだけで全工程を回すのは重い | 名前と概要のみ。未検証 |
| OpenEvolve / ShinkaEvolve | コードを進化的に変異・選抜 | 特徴量関数の探索に将来利用できる | 過去ログで言及あり、未検証 |

### 7.2 役割と守るべき境界

- 研究計画（Claude、定型なら Qwen3.6-27B）: 仮説ツリーから次の仮説を選び、実験 manifest を書く
- 実装（Qwen3-Coder-30B-A3B、opencode）: `experiments/<id>/strategy.py` の1ファイルだけを編集する
- 実行（既存ハーネス、変更禁止）: Validation だけで固定時間内に評価し、負対照（シャッフル系列）も同時に回す
- 保持/破棄ゲート: 現行最良をノイズ幅以上上回り、かつ負対照では改善しない場合だけ保持。それ以外は git で破棄
- 独立Judge（Claudeまたは別モデル）: ループが触れない Holdout で定期的に判定し、試行数ぶんの多重比較補正をかける
- 探索台帳: 全試行を探索グラフ（親試行・差分ハッシュ・指標・判定）として `evidence/research_cycles/` に残す
- 停止条件: 1サイクル12実験、1セッション120分（AGENTS.md の既存上限）

### 7.3 GPUの時分割

16GBではローカルLLMと予測モデルが同時に乗りません。実装フェーズではLLMを載せ、実行フェーズの前にLLMをアンロードしてから既存のGPUリースを取ります。小型モデル（Chronos-3 tiny/mini、Timestral-5M、Toto-2.0 22M）に絞ればCPU実行も選べ、ループの回転が速くなります。

## ロードマップと次のアクション

7週間で4段階に分け、各段階の終わりにゲートを置く案です。日付は作業量からの見積もりで、確定ではありません。

*Diagram: 7週間・4段階で、各段階の終わりにゲートを置く（案） (ロードマップ案 · 4段階、4ゲート)*

P0 基盤整備 · 12/22〜12/28 · Skill・テンプレ導入 · 台帳と状態管理 · 1タスクを試走\
P1 TSFM追加 · 12/29〜1/11 · Chronos-3 · TimesFM-3.0 · Timestral · PMF共通層\
P2 表形式・検索型 · 1/12〜1/25 · TabPFN-3.5 · Kumo-Tabular · RAF＋有効性ゲート\
P3 自律研究 · 1/26〜2/8 · 12実験/サイクル · 探索台帳の運用 · Holdoutで判定\
G0 1タスク完走 · ローカルLLM単独で\
G1 ランタイム認証 · 負対照も通過\
G2 Judge評価 · 採否を確定\
G3 成果報告 · 初回成功率も集計

P0 のゲートが最重要です。ローカルLLMがテンプレートどおりのカードで1タスクを完走できなければ、P1以降の前にカードの形式を直します。

### 次のアクション

- [ ] 下記の専用Skill案（提案カード）を保存し、リポジトリの `.claude/skills/` に配置する
- [ ] superpowers と OpenSpec の固定SHAを決め、導入可否をADRに記録する
- [ ] `specs/012-chronos3-adapter/` をテンプレートどおり作り、ローカルLLMで1タスクを試走する（Phase 0 のゲート）
- [ ] Chronos-3 / TimesFM-3.0 / Timestral の HF revision を固定して `specs/004-tsfm-revision-pins` に登録する
- [ ] 試走結果からタスクカードの書き方を見直し、初回成功率を記録し始める

## 出典

2026-12-21 に開いて確認したページです。モデルの規模・ライセンス・ダウンロード数は Hugging Face Hub の API から同日に取得しました。ベンチマーク値はすべて開発元または記事の自己申告で、本プロジェクトでは未再現です。

- [Amazon Chronos-3（MarkTechPost, 2026-12-05）](https://www.marktechpost.com/2026/12/05/amazon-chronos-3-time-series-foundation-model/)
- [Timestral, t0, Tabby, Morpheus-2.0 Compared on GIFT-Eval（Towards Data Science）](https://towardsdatascience.com/timestral-t0-tabby-and-morpheus-20-compared-on-gift-eval/)
- [TabPFN-3.5 Technical Report（arXiv 2609.17895）](https://arxiv.org/pdf/2609.17895)
- [NVIDIA Releases Kumo Tabular（MarkTechPost, 2026-09-30）](https://www.marktechpost.com/2026/09/30/nvidia-releases-kumo-tabular/?amp=1)
- [Introducing TabFM（Google Research Blog, 2026-06-30）](https://research.google/blog/introducing-tabfm-a-zero-shot-foundation-model-for-tabular-data/)
- [karpathy/autoresearch](https://github.com/karpathy/autoresearch)
- [XScientist: A Git-Like Research Protocol（HF Papers 2607.12301）](https://huggingface.co/papers/2607.12301)
- [opencode Skills ドキュメント](https://opencode.ai/docs/skills)
- [OpenCode & OpenSpec: SDD in practice](https://martinlwx.github.io/en/when-opencode-meet-openspec-sdd-in-practice/)
- Hugging Face モデルページ: [chronos-3-base](https://huggingface.co/amazon/chronos-3-base)、[timesfm-3.0-pytorch](https://huggingface.co/google/timesfm-3.0-pytorch)、[Timestral-209M](https://huggingface.co/mistralai/Timestral-209M)、[Toto-2.0-2.5B](https://huggingface.co/Datadog/Toto-2.0-2.5B)、[tabpfn\_3\_5](https://huggingface.co/Prior-Labs/tabpfn_3_5)、[Kumo-Tabular](https://huggingface.co/nvidia/Kumo-Tabular)、[tabfm-1.1.0](https://huggingface.co/google/tabfm-1.1.0-pytorch)、[EXAONE-Tabular](https://huggingface.co/LG-AI-Research/EXAONE-Tabular)、[causilo-1.5](https://huggingface.co/nums-ai/causilo-1.5)、[timeh2o-v1](https://huggingface.co/h2oai/timeh2o-v1)
- 社内資料: inventory\_20261221-231733.txt、研究ログ「統合研究基盤設計」（第69回まで）、「研究用Skill調査」「研究結果の管理方針」、`loto_forecast_platform` の AGENTS.md（v4.8）
