## Purpose

定義測速照相機的資料模型與政府開放資料的匯入流程。系統將每支相機對應到最近的路段，讓路徑規劃服務能依路段查詢沿途的測速照相機。
## Requirements
### Requirement: SpeedCamera 資料模型
系統 SHALL 定義 `speed_camera` 資料表儲存測速照相機資訊。

#### Scenario: 資料表結構
- **WHEN** 檢查資料庫 schema
- **THEN** SHALL 存在 `speed_camera` 表，包含欄位：`id`（SERIAL PRIMARY KEY）、`latitude`（DOUBLE PRECISION NOT NULL）、`longitude`（DOUBLE PRECISION NOT NULL）、`direction`（VARCHAR）、`speed_limit`（INTEGER NOT NULL）、`address`（VARCHAR）、`nearest_edge_id`（INTEGER, REFERENCES traffic_edge）

### Requirement: 測速照相機資料 Seed
系統 SHALL 在啟動時從 data.taipei「臺北市固定測速照相地點表」CSV 匯入測速照相機，並依拍攝方向對應到路段。

#### Scenario: 首次 seed
- **WHEN** multiagent-service 啟動且 `speed_camera` 表為空、路網已存在
- **THEN** SHALL 讀取隨服務提供的 `seed/taipei_speed_cameras.csv`（可用 `SPEED_CAMERA_CSV` 覆寫），使用 `設置路段`、`設置地點`、`緯度`、`經度`、`拍攝方向`、`速限`
- **AND** 無法解析座標的資料列 SHALL 略過

#### Scenario: 依方向對應路段
- **WHEN** 相機標示「北向南」這類單一方向
- **THEN** SHALL 只對應 50 公尺內、行駛方向相差小於 90 度的路段；同名道路優先於較近的橫向道路
- **AND** 「東西雙向」SHALL 為兩個方向各存一筆；只標示雙向而無法判讀方向時，SHALL 存最近路段及其反向路段

#### Scenario: 找不到同向道路
- **WHEN** 50 公尺內沒有符合方向的路段
- **THEN** SHALL 不匯入該相機，並在 log 記下數量

#### Scenario: 已有資料時跳過
- **WHEN** `speed_camera` 表已有資料
- **THEN** SHALL 跳過 seed 並記錄 info log

#### Scenario: CSV 檔案不存在或筆數過少
- **WHEN** CSV 不存在，或匯入的相機少於 `SPEED_CAMERA_MIN_ROWS`（預設 100）
- **THEN** SHALL 記錄 error log、在 `/health` 標示測速資料不完整，服務繼續啟動

### Requirement: 路徑沿途測速照相機查詢
系統 SHALL 支援根據一組 edge_id 查詢沿途的測速照相機。

#### Scenario: 查詢成功
- **WHEN** 給定一組 edge_id 清單
- **THEN** SHALL 回傳所有 `nearest_edge_id` 在清單中的 SpeedCamera 紀錄
- **AND** 每筆紀錄包含 latitude、longitude、direction、speed_limit、address、nearest_edge_id

