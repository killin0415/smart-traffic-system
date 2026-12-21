## Why

`add-cctv-queue-detection` 已完成程式、整合流程與模擬 Demo，但還沒有實拍資料，所以沒有 MAE、F1，也不能說明實際路口的辨識準確度。使用者於 2026-12-22 決定專題先以模擬素材展示，把 8 項依賴實拍影片的任務移到這個 change，讓前一個 change 可以歸檔。

**目前暫緩，沒有排程。** 決定錄製實拍影片時才開始；若確定不做，可直接移除本 change，已歸檔的規格與程式不需回滾。

## What Changes

- **選點與校準**：選出看得清楚停止線、上游停等區和號誌的鏡頭，分別量測尖峰、離峰的相鄰綠燈起點間隔 `P`，並留下可查核的紀錄。
- **資料集**：錄製並人工標註至少 60 個可用週期，依 `session_id` 切分開發集與測試集。目前 `dataset/labels.csv` 只有標題列。
- **訓練與評估**：以實拍資料產生決策樹模型、規則文字和 MAE／F1 報告，逐筆分析誤判原因。
- **實拍 Demo 驗收**：以實拍素材在隔離環境重跑正常、連續未消散、循環與改道流程。
- **啟用條件**：評估 PASS 且實拍 Demo 通過後，鏡頭才能加入正式的 `config/cameras.json`，且不在啟動時自動重播舊片。目前清單為空。

不改服務程式、Kafka 契約、HTTP API、DB schema 或環境變數，沒有 BREAKING 變更。

## Capabilities

### New Capabilities

無。

### Modified Capabilities

- `cctv-video-source`：新增「正式攝影機啟用條件」，規定校準紀錄、評估與驗收結果，以及正式清單的重播設定。
- `cctv-dataset-evaluation`：新增「實拍驗收成果」，規定要提交的檔案、定案順序與誤判分析。

兩者都只新增 requirement，既有內容不變。

## Impact

- **前置條件**：`add-cctv-queue-detection` 已歸檔，`cctv-video-source`、`cctv-dataset-evaluation` 已在 `openspec/specs/`。
- **資料與設定**：`backend/cctv-service/` 下的 `dataset/labels.csv`、`dataset/splits.json`、`models/queue_tree.joblib`、`reports/`，以及達標後的 `config/cameras.json`。
- **文件**：`references/cctv-daylight-calibration.md`、`references/cctv-queue-acceptance.md`、`backend/cctv-service/README.md`。
- **原始影片**：只放在本機 `data/cctv/clips/`，不納入版控，也不公開播放。
- **執行環境**：啟用前正式環境行為不變。啟用後仍不會自動加時；只有操作者手動啟動單段即時擷取或重播時，才會影響路線。
- **人力**：主要成本是錄製與人工標註，見 design。
