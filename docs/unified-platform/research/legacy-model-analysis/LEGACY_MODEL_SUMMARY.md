# 過去モデル分析結果 — わかりやすい要約

2026-12-08 / #417 / #437。過去の報告値を保存する資料。今回の元CSV再計算は未実施（LEGACY_UNVERIFIED）。[詳細分析](LEGACY_MODEL_ANALYSIS.md)

## 結論

複雑なAIを増やすより、モデルの選び方、データの与え方、精度の測り方を改善することが重要。約56万件・28モデルという報告規模でも、同じ抽選を繰り返し評価した可能性があり、独立した約56万回の予測ではない。

| ゲーム | AIのHit@±1 | 固定値予測 | 差（ポイント） |
|---|---:|---:|---:|
| Bingo5 | 69.85% | 60.17% | +9.68 |
| Numbers4 | 31.98% | 27.62% | +4.36 |
| Loto6 | 17.33% | 16.65% | +0.68 |
| Numbers3 | 39.86% | 43.82% | -3.96 |
| Mini Loto | 26.93% | 31.71% | -4.78 |
| Loto7 | 20.71% | 28.59% | -7.88 |

実際の数字が5なら4・5・6の予測を成功とするのがHit@±1。全数字が当たる確率ではない。Bingo5は優先再検証候補。Numbers3やLoto7では固定値を下回る結果が報告された。

| ゲーム | 再検証候補 |
|---|---|
| Bingo5 | KAN、TCN、MLP、TFT |
| Numbers3 | TiDE、DLinear、KAN |
| Numbers4 | TFT、KAN |
| Mini Loto | TCN、SOFTS |
| Loto6 | KAN、MLP |
| Loto7 | NLinear、KAN、SOFTS |

候補は単変量対応を確認して採用する。過去の順位は公平な再試験の結果ではない。Standard/Robust-IQR、MAE/Huber/RMSE、Optuna/Ray、20〜30試行を最初の比較候補にする。特徴量を増やすだけでは改善しない。

90%以上の464件のうち462件は10行評価。高精度でも未使用期間で再現しなければ採用しない。データ名の不一致、来歴欠損、MAE/RMSE同値、異常予測、評価期間の反復を修正する。全資産は保全し、独立した再検証を行う。

## 関連資料

- [全モデル順位](MODEL_RANKING.csv) / [ゲーム別候補](GAME_MODEL_RANKING.csv)
- [パラメータ](HYPERPARAMETER_ANALYSIS.csv) / [位置別](POSITION_ANALYSIS.csv) / [特徴量](FEATURE_ANALYSIS.csv)
- [データ品質](DATA_QUALITY_AUDIT.md) / [研究優先順位](RESEARCH_PRIORITIES.md) / [再検証](REVALIDATION_PLAN.md) / [元資料来歴](SOURCE_MANIFEST.json)
