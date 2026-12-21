# cctv-dataset-evaluation Specification

## Purpose

定義回堵判讀所需的人工標註格式、開發集與測試集切分、決策樹訓練，以及剩餘車數 MAE 與回堵 F1 的評估報告。這裡規定流程與門檻，不代表已有實拍資料或已達標。

## Requirements
### Requirement: 週期標註格式
每個可用號誌週期的人工標註 SHALL 存放在 `backend/cctv-service/dataset/labels.csv`，欄位為：`camera_id`、`session_id`、`cycle_idx`、`green_start_s`、`green_end_s`（相對於片段開頭的秒數）、`queued_at_green_start`、`remaining_at_green_end`、`uncleared`（0 或 1，人工判斷該週期原車列是否未消散）、`scenario`（`smooth`、`normal_wait`、`congested` 之一）。原始影片 SHALL 放在 `data/cctv/clips/`（不納入版控）；標註、切分檔、模型與評估報告 SHALL 放在 `backend/cctv-service/` 下並納入版控。

每段從首幀暖機 1 秒，只標註 `1 ≤ green_start_s < green_end_s ≤ duration_s` 且起訖完整可見的週期。開頭已綠、暖機中轉綠或跨片段結束的週期 SHALL NOT 納入。已逐段檢視但沒有可用週期時，SHALL 在該段 sidecar 手動標示 `no_valid_cycle: true`，不得用虛構標註或排隊 0 輛代替。此標記預設為 `false`，與有效標註互斥；這類片段只能作重播銜接，不進 `dev`、`test`、總數、訓練或評估分母。

有標註的片段 SHALL 通過 `cctv-video-source` 重播預檢的同一套擷取時間檢查，否則綠燈秒數不可信，不得用於訓練或評估。

#### Scenario: 標註驗證通過
- **WHEN** 每列符合上述時間界線，車數均為整數且 `0 ≤ remaining_at_green_end ≤ queued_at_green_start`、`uncleared ∈ {0, 1}`、`scenario` 為合法值，`(camera_id, session_id, cycle_idx)` 不重複且同段綠燈時間區間不重疊
- **THEN** 標註驗證 SHALL 通過

#### Scenario: 整段沒有可用週期
- **WHEN** 一段片段只有第 0.5 秒轉綠的暖機週期和結尾未完整的綠燈
- **THEN** SHALL 標示 `no_valid_cycle: true` 並排除於資料集；若同時有標註列或分組，驗證 SHALL 失敗並列出 `session_id`

#### Scenario: 標註在時間失真的片段上
- **WHEN** 有標註的片段擷取時間有 ≥ 1 秒缺口、曾被估算，或與 MP4 時間相差超過片長的 5%
- **THEN** 資料集驗證 SHALL 失敗並指出 `session_id`，訓練與評估皆不執行

#### Scenario: 標註有誤
- **WHEN** 任一列違反上述條件
- **THEN** 腳本 SHALL 以非零 exit code 結束，錯誤訊息 SHALL 指出列號與違反的條件

### Requirement: 資料集規模與切分
`backend/cctv-service/dataset/splits.json` SHALL 以錄製片段（`session_id`）為單位，列出 `dev` 與 `test` 兩組；同一 `session_id` SHALL NOT 重複或跨組，兩組皆不可為空。兩組聯集 SHALL 等於 `labels.csv` 中的 `session_id` 集合，且同一組相接錄製的 Demo 片段中有標註者 SHALL 放在同一組。資料集 SHALL 至少有 60 個標註週期，且 `smooth`、`normal_wait`、`congested` 三種情境各至少 1 個週期；測試集 SHALL 至少有 20 個週期，其中至少 5 個 `uncleared = 1`。

#### Scenario: 切分有效
- **WHEN** 資料集符合上述規模與切分條件
- **THEN** 資料集驗證 SHALL 通過；訓練及評估共用同一次全量資料驗證規則

#### Scenario: 片段同時在兩組
- **WHEN** 某 `session_id` 同時列在 `dev` 與 `test`
- **THEN** 腳本 SHALL 以非零 exit code 結束，並列出重複的 `session_id`

#### Scenario: 片段未被分組
- **WHEN** `labels.csv` 中有 `session_id` 不在 `dev` 也不在 `test`
- **THEN** 腳本 SHALL 以非零 exit code 結束，並列出未分組的 `session_id`

#### Scenario: 測試集回堵週期不足
- **WHEN** 測試集中 `uncleared = 1` 的週期少於 5 個
- **THEN** 腳本 SHALL 以非零 exit code 結束，並說明 F1 需要足夠的正類樣本

### Requirement: 決策樹訓練
系統 SHALL 提供 `backend/cctv-service/scripts/train_queue_classifier.py`：完成資料集驗證後只使用 `dev` 片段，以標註的綠燈起訖作為相位來源跑完辨識與追蹤流程，取得每個週期的 `[remaining_ratio, crossed_during_green]`，以標註的 `uncleared` 訓練 `DecisionTreeClassifier(max_depth=3, class_weight="balanced", random_state=0)`。辨識結果 `queued_at_green_start = 0` 的週期 SHALL NOT 納入訓練。

#### Scenario: 訓練完成
- **WHEN** 資料集驗證通過，且過濾後的 `dev` 樣本仍含 `uncleared` 兩種標籤
- **THEN** SHALL 寫出 `backend/cctv-service/models/queue_tree.joblib`，並寫出 `backend/cctv-service/reports/queue_tree.txt`（以文字列出決策樹規則）

#### Scenario: 不使用測試集訓練
- **WHEN** 訓練腳本對共用的 CSV、切分檔及 sidecar 執行上述完整性與樣本數檢查
- **THEN** 除該檢查所需的中繼資料與標註外，SHALL NOT 讀取 `test` 影像，SHALL NOT 使用任何 `test` 樣本的特徵或標籤擬合或調整模型

#### Scenario: 可訓練樣本不足
- **WHEN** 排除辨識為空車列的週期後，`dev` 為空或只剩一種標籤
- **THEN** 訓練 SHALL 以非零 exit code 結束並提示補足開發集，SHALL NOT 改用 `test` 補樣本

### Requirement: 評估與驗收報告
系統 SHALL 提供 `backend/cctv-service/scripts/evaluate_queue.py`：只使用 `test` 片段，以標註的綠燈起訖作為相位來源跑完整流程，計算：
- 每週期 `remaining_at_green_end` 預測值與標註值的平均絕對誤差（MAE），目標 ≤ 2 輛。
- 以 `uncleared = 1` 為正類的 F1，目標 ≥ 0.80（`queued_at_green_start = 0` 的週期依服務規則判為已消散後一併計入）。

訓練及評估 SHALL 使用與服務一致的暖機、抽幀與週期邊界規則。任何應處理的有效標註因影片缺失或讀取中斷而無法取得完整結果時，腳本 SHALL 以非零 exit code 結束並指出 `session_id`，SHALL NOT 默默縮小樣本數。

報告 SHALL 寫到 `backend/cctv-service/reports/evaluation.md` 與 `evaluation.json`，內容包含測試週期數、MAE、precision、recall、F1、混淆矩陣（TP／FP／FN／TN 數量）、依 `scenario` 分組的 MAE、各車種（`car`、`motorcycle`、`bus`、`truck`）的已確認追蹤數量、每個誤判週期的 `session_id` 與 `cycle_idx`，以及兩項目標是否達成。兩個檔案每次評估都會重寫；誤判原因的人工分析 SHALL 另存於同目錄的 `error-analysis.md`，腳本 SHALL NOT 改動它。

#### Scenario: 達成目標
- **WHEN** MAE ≤ 2 且 F1 ≥ 0.80
- **THEN** 報告 SHALL 標示 PASS，腳本 SHALL 以 exit code 0 結束

#### Scenario: 未達目標
- **WHEN** MAE > 2 或 F1 < 0.80
- **THEN** 報告 SHALL 標示 FAIL 並列出未達成的項目，腳本 SHALL 以 exit code 1 結束

#### Scenario: 模型檔不存在
- **WHEN** 找不到 `models/queue_tree.joblib`
- **THEN** 腳本 SHALL 以非零 exit code 結束，並提示先執行訓練腳本

### Requirement: 準確度宣稱限用實拍資料
文件、報告與 Demo 中的 MAE、F1 或其他辨識準確度實測值 SHALL 只取自通過資料集驗證的實拍測試集。模擬素材（重複影格、假設的號誌或時間、測試用分類樹）SHALL NOT 寫入納入版控的 `labels.csv`、`splits.json`、模型或評估報告；隔離環境可自備標註供重播，展示時 SHALL 標明為模擬資料。資料集驗證無法分辨素材是否為模擬，加入標註前 SHALL 由人工確認影片來源。

#### Scenario: 尚無實拍資料
- **WHEN** 沒有通過資料集驗證的實拍測試集
- **THEN** 文件 SHALL 說明辨識準確度尚未驗收，SHALL NOT 列出 MAE 或 F1 的實測值；目標門檻不在此限

#### Scenario: 展示模擬 Demo
- **WHEN** 以重複影格或假設的號誌時間展示改道流程
- **THEN** 畫面或說明 SHALL 標明模擬資料，並說明它不代表路口實況或辨識準確度
