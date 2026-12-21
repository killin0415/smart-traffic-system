## ADDED Requirements

### Requirement: 實拍驗收成果
第一次以實拍資料訓練前，`backend/cctv-service/` 下的 `dataset/labels.csv`、`dataset/splits.json` 與 `reports/cameras.json`（訓練、評估與隔離驗收共用的攝影機設定）SHALL 先單獨提交。`reports/cameras.json` 的 `replay_clips` SHALL 列出 Demo 片段，讓資料集驗證能檢查相接片段是否同組。

訓練與評估 SHALL 以 `--cameras reports/cameras.json` 執行。完成後 `models/queue_tree.joblib`、`reports/queue_tree.txt`、`reports/evaluation.md`、`reports/evaluation.json` 與 `reports/error-analysis.md` SHALL 納入版控。原始影片 SHALL NOT 納入版控。

`references/cctv-queue-acceptance.md` SHALL 記錄上述定案 commit、模型檔的 SHA-256、鏡頭、方向、錄製時段、測試週期數、未消散週期數、MAE、F1 與混淆矩陣。

SHALL NOT 依測試集結果調整切分、模型參數或判讀規則後，再以同一測試集宣稱達標。定案後若更正標註錯誤，SHALL 另行提交並說明原因，再重新訓練與評估。

`error-analysis.md` SHALL 逐筆列出 `evaluation.json` 中每個誤判週期的 `session_id`、`cycle_idx` 與回看原片後判定的原因（例如遮擋、追蹤 ID 切換、機車漏檢），無法判定時 SHALL 註明不確定。

#### Scenario: 達成目標
- **WHEN** 評估報告為 PASS，且所有誤判週期都已分析
- **THEN** 驗收文件 SHALL 列出上述紀錄；從定案 commit 到評估成果的提交之間，標註、切分與 `reports/cameras.json` SHALL 沒有差異

#### Scenario: 未達成目標
- **WHEN** MAE > 2 或 F1 < 0.80
- **THEN** FAIL 報告與誤判分析 SHALL 照樣納入版控，驗收文件 SHALL 寫明未達標的項目，SHALL NOT 更換切分重跑到通過

#### Scenario: 沒有誤判但車數誤差過大
- **WHEN** `evaluation.json` 的誤判清單為空，但 MAE > 2
- **THEN** `error-analysis.md` SHALL 註明分類誤判為 0，並說明剩餘車數誤差的主要來源

#### Scenario: 沒有誤判且達標
- **WHEN** 評估報告為 PASS 且誤判清單為空
- **THEN** `error-analysis.md` SHALL 註明誤判數為 0 及對應的測試週期數
