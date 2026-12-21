# weight-provider Specification

## Purpose
定義如何由 VD 車速、同類道路平均與校正後速限估算每條路段的基礎行駛時間，並套用到 in-memory 路網。

## Requirements
### Requirement: WeightProvider Protocol 介面
系統 SHALL 定義 `WeightProvider` Protocol，作為 A* 與速度估算之間的契約。

#### Scenario: Protocol 包含三個必要方法
- **WHEN** 檢查 `src/agents/weight_provider.py`
- **THEN** SHALL 存在 `WeightProvider` Protocol，含 `async rebuild(session_factory)`、`get_speed(edge) -> tuple[float, str]`、`apply_to_graph(graph) -> None`

#### Scenario: get_speed 標示資料來源
- **WHEN** 呼叫 `TaipeiWeightProvider.get_speed(edge)`
- **THEN** SHALL 回傳 `(speed_kmh, source)`，`source` 為 `vd_spatial`、`class_avg`、`calibrated_max` 或 `fallback_default`

### Requirement: 三層車速估算
`TaipeiWeightProvider` SHALL 依序以鄰近 VD、同類道路平均、校正後速限估算路段車速。

#### Scenario: 第一層：鄰近 VD
- **WHEN** 路段兩端點的中點在 0.01 度（約 1 公里）內有 VD 讀數
- **THEN** SHALL 取最近至多 3 個 VD，以距離倒數加權平均，來源為 `vd_spatial`；距離不做經度修正

#### Scenario: 第二層：同類道路平均
- **WHEN** 第一層沒有可用 VD，但該 `road_class` 有 VD 平均車速
- **THEN** SHALL 使用該平均車速，來源為 `class_avg`

#### Scenario: 第三層：校正後速限
- **WHEN** 前兩層都不可用
- **THEN** SHALL 使用 `速限 × calibration[road_class]`，來源為 `calibrated_max`；路段沒有速限時用該類別預設速限，類別沒有校正係數時用 0.5

### Requirement: 校正係數由 VD 資料推得
系統 SHALL 以 VD 實測平均車速除以該類別預設速限，得到第三層的校正係數。預設速限 SHALL 只定義在 SQL function `default_maxspeed(highway)`，Python 端 SHALL NOT 另存一份。

#### Scenario: 計算係數
- **WHEN** `primary` 的 VD 平均車速為 25 km/h、預設速限為 50 km/h
- **THEN** `calibration['primary']` SHALL 為 0.5

#### Scenario: 讀取預設速限
- **WHEN** 執行 `rebuild()`
- **THEN** SHALL 以 SQL 呼叫 `default_maxspeed()` 取得各類別預設速限

#### Scenario: 類別沒有 VD
- **WHEN** 某類別（例如 `living_street`）沒有任何 VD 讀數
- **THEN** 該類別 SHALL 沒有校正係數，第三層改用 0.5

### Requirement: 由最近 10 分鐘讀數重建
`rebuild()` SHALL 只使用最近 10 分鐘內、車速大於 0 的 VD 讀數。

#### Scenario: 每個 VD 一個車速
- **WHEN** 某 VD 有多個車道的讀數
- **THEN** SHALL 取每個車道最新一筆，再對車道取平均

#### Scenario: 沒有讀數
- **WHEN** 最近 10 分鐘沒有任何有效讀數
- **THEN** SHALL 記 warning 並讓所有路段使用第三層，SHALL NOT 使服務啟動失敗

### Requirement: 套用 weight 到 in-memory graph
WeightProvider SHALL 對 graph 中每條 edge 寫入基礎行駛時間，並更新 A* 的速度上界。

#### Scenario: 更新所有 edge
- **WHEN** 呼叫 `TaipeiWeightProvider.apply_to_graph(graph)`
- **THEN** 每條 edge 的權重 SHALL 為 `length_km / max(speed_kmh, 5.0)` 小時，並同時寫入 adjacency 與 reverse adjacency
- **AND** SHALL 重新計算 heuristic 用的速度上界

#### Scenario: 與回堵加時的關係
- **WHEN** 實際服務以 `QueueAwareWeightProvider` 包住本 provider
- **THEN** 本 provider 寫入的數值 SHALL 為基礎權重，回堵加時由外層在其後疊加一次，見 `queue-aware-routing`

### Requirement: PersonalizedWeightProvider 預留
系統 SHALL 提供 `PersonalizedWeightProvider(base, user_id)`，日後實作個人化時不需修改 A*。

#### Scenario: 目前直接轉交
- **WHEN** 呼叫其 `rebuild()`、`get_speed()` 或 `apply_to_graph()`
- **THEN** SHALL 直接轉交 `base`，結果與未包裝時相同

