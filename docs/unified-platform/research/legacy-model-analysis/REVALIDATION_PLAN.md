# 過去モデル再検証計画

状態 PROPOSED / EXECUTION_PENDING。Issue #417、#416、#422、#423、#425。既存Q01〜Q12・正式48受入条件を変更しない。

1. 元CSV、JSON、Parquet、実験ログ、モデルを読み取り専用でinventory化。source SHA-256、パーサ版、dataset、protocol、model revision、seed、fold、draw_id、予測時刻を記録。実モデルと評価結果を対応付け、欠損はLEGACY_UNVERIFIEDで隔離。
2. 生予測と後処理を分離。finite、合法範囲、Bingo5 geometry、順序、重複、MAE/MSE/RMSEの算式、予測失敗を検証。原本を上書きしない。
3. 全6ゲームを抽選時刻順でTrain/Validation/Holdout/Prospectiveに分割。train内だけでfit、特徴量生成、HPOを実施。モデル間で同一fold、期間、seed集合、予算を使用。位置別固定値、理論分布、過去平均、頻度等のbaselineを設定。テスト期間から固定値を選ばない。
4. Hit@±1を主指標、MAE/MSE/RMSE、完全一致、位置別・全位置率、予測失敗率を副指標にする。OOFは時間順の未見予測のみ。負対照（シャッフル等）は依存構造に注意して設計。予測を結果判明前にhash固定。
5. Bingo5のKAN/TCN/MLP/TFT等から同一条件で開始し、Numbers3、Numbers4、Mini Loto、Loto6、Loto7へ展開。能力検査に適合する単変量・外生付き単変量を対象にする。複数seed、抽選単位の不確実性、同一抽選の対応比較、多重比較補正。初期候補の選択と独立評価を分ける。
6. scaler、loss、入力長、学習率、max_steps、特徴量の個別比較。予測分布の較正、Hit@±1最適決定、OOF ensembleを独立評価。90%は研究目標であり、性能向上が確認できなければ採用しない。
7. MLflow等に固定SHA、データhash、環境、seed、設定、Run ID、指標、終了コード、時間、VRAM、失敗理由、独立Judgeを記録。基盤モデルはrevision/device/shape/finite/解放を実測。既存資産を保全し、正式受入は原本と照合して別途判定。

CPU最大8並列、GPU排他1、writer1、各task修復最大5、transient retry2、skill改善3、全体修復20、session120分、研究cycle12実験。実行はローカル、リモートは承認済みコード・資料・証跡。Actions停止、main直接変更・無断merge禁止。今回は文書保存のみで学習・実行・受入は未実施。
