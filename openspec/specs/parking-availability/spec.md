# parking-availability Specification

## Purpose
定義停車場靜態資料與剩餘車位的匯入方式，以及如何只用新鮮資料推薦終點附近的停車場，並分辨「附近沒有車位」與「沒有資料」。

## Requirements
### Requirement: 停車場靜態資料
系統 SHALL 從臺北市停車場資訊 V2（data.taipei `d5c0656b-5250-4179-a491-c94daa56ef2c`）的 `TCMSV_alldesc.xml` 匯入停車場。

#### Scenario: 首次匯入
- **WHEN** `parking_lot` 還沒有來源停車場
- **THEN** SHALL 以來源字串 ID 存入 `source_id`，內部整數 `id` 維持對外格式，並把 TWD97（EPSG:3826）座標轉為 WGS84
- **AND** 缺少 ID 或座標的停車場 SHALL 略過

#### Scenario: 已有資料時跳過
- **WHEN** `parking_lot` 已有來源停車場
- **THEN** SHALL 跳過匯入

#### Scenario: 來源無法取得
- **WHEN** 下載或解析失敗
- **THEN** SHALL 記 warning 並繼續啟動，之後每輪更新若資料表仍為空則重試

### Requirement: 剩餘車位定時更新
系統 SHALL 每 `PARKING_REFRESH_SECONDS` 秒（預設 300）讀取 `TCMSV_allavailable.xml`，寫入 `parking_availability` hypertable，主鍵為 `(ts, lot_id)`，保留 30 天。

#### Scenario: 使用來源時間
- **WHEN** 寫入一批剩餘車位
- **THEN** `ts` SHALL 為來源的 `UPDATETIME`，不是抓取時間；沒有可讀的 `UPDATETIME` 時 SHALL 拒絕整批

#### Scenario: 無資料標記
- **WHEN** 剩餘車位為負值（例如 `-9`）或空白
- **THEN** SHALL 存為 NULL，不得當作 0

#### Scenario: 來源沒有內容或抓取失敗
- **WHEN** 來源只有 `UPDATETIME`、沒有停車場，或抓取失敗
- **THEN** SHALL 記錄狀態並繼續下一輪，`/health` 的停車資料 SHALL 顯示為不新鮮，但不影響服務就緒

### Requirement: 終點附近停車場查詢
系統 SHALL 推薦終點 1 公里內、剩餘車位至少 10 個的停車場，由近到遠最多 5 個。

#### Scenario: 只用新鮮資料
- **WHEN** 停車場最近一筆讀數距今超過 `PARKING_MAX_AGE_MINUTES`（預設 20）分鐘
- **THEN** SHALL NOT 推薦該停車場

#### Scenario: 回傳欄位
- **WHEN** 有符合條件的停車場
- **THEN** 每筆 SHALL 包含 `id`、`name`、`address`、`latitude`、`longitude`、`available_car`、`distance_m`

#### Scenario: 區分沒有車位與沒有資料
- **WHEN** 沒有可推薦的停車場
- **THEN** 有新鮮資料時狀態 SHALL 為 `none_nearby`，否則 SHALL 為 `unavailable`

