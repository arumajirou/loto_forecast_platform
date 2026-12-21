# language: ja
# Program 005 acceptance scenarios. Each scenario names the pytest ids or gate evidence that prove it.
# Human-readable ATDD; not executed by pytest-bdd (see pm/methodology-gap-audit.md #3).
機能: 最新研究モデルの追加と検証（program 005）

  # proof: tests/models/providers/test_chronos3_provider.py::test_predict_returns_median_shape_7
  #        tests/models/providers/test_chronos3_provider.py::test_quantiles_monotonic
  シナリオ: Chronos-3 が中央値予測と単調な分位点を返す
    前提 MiniLoto形式の合成履歴520回がある
    かつ 隔離環境のrunnerがstatus OKを返す
    もし Chronos3Provider.predict を実行する
    なら 7要素の有限な予測が返る
    かつ 予測は各位置の0.5分位点と一致する
    かつ 分位点は水準方向に減少しない

  # proof: tests/models/providers/test_chronos3_provider.py::test_nan_history_rejected
  #        tests/models/providers/test_chronos3_provider.py::test_missing_columns_rejected
  シナリオ: 不正な履歴はrunnerを起動せずに拒否する
    前提 欠損値または必須列の欠落を含む履歴がある
    もし predict を実行する
    なら INVALID_REQUEST で停止する
    かつ runnerは1回も起動されない

  # proof: tests/scripts/test_run_chronos_3_provider.py::test_runner_rejects_unsupported_request
  #        tests/scripts/test_run_chronos_3_provider.py::test_runner_rejects_pinned_hash_mismatch
  シナリオ: 固定されていないモデルや重みを読み込まない
    前提 model_id・repo_id・revisionのいずれかが固定値と異なる要求、または重みハッシュが一致しないスナップショットがある
    もし runnerを実行する
    なら status OK 以外の応答を書き出して終了コード0で終わる
    かつ パイプラインは生成されない

  # proof: ledger line kind=runtime_certification (T-0607), gate G1
  シナリオ: GPU実行の前にローカルLLMを解放する
    前提 ローカルLLMがGPUにロードされている
    もし 予測モデルのGPU実行を開始する
    なら LLMモデルが先にアンロードされる
    かつ ピークVRAMが14GB以下で記録される
    かつ 実行後にモデルが解放される

  # proof: spec 013 tests + ledger line kind=judge (gate G2)
  シナリオ: 負対照でも改善が出るモデルを不採用にする
    前提 時間シャッフル系列と一様乱数系列の負対照がある
    もし 新モデルを評価する
    なら 負対照でHolm補正後に有意な改善が出た場合はREJECTEDとして記録する
    かつ REJECTEDでも完了として扱い結果を残す

  # proof: reviewer recomputes sha256 of test files == tasks.yaml test_hash (gate G0)
  シナリオ: ローカルLLMはテストを変更しない
    前提 タスクカードにtest_hashが記録されている
    もし ローカルLLMが実装を完了する
    なら テストファイルのSHA-256がtest_hashと一致する
    かつ 変更ファイルはallowed_paths内に収まる
