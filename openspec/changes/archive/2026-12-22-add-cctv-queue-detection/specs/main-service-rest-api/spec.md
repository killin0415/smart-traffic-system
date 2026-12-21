## MODIFIED Requirements

### Requirement: routeResult 反序列化欄位命名兼容
main-service 從 Kafka `chat.response` / `route.response` 收到的 JSON 內部欄位使用 snake_case（multiagent 端 Python 慣例），但 main-service 對外 HTTP 回應使用 camelCase。`RouteResponse` / `RouteItem` / `TimeBreakdown` / `SpeedCamera` / `ParkingSuggestion` / `QueueCamera` / `QueueCycle` / `QueueBaseline` DTO SHALL 同時接受 snake_case 與 camelCase 欄位反序列化。回堵相關欄位 SHALL 有預設值：`RouteItem.timeBreakdown = null`、`QueueCamera.trafficLevel = null`、`QueueCamera.penaltySeconds = null`、`QueueCamera.approachEdgeId = null`、`RouteItem.queueDelayMin = 0.0`、`RouteItem.queueCameras = emptyList()`、`RouteResponse.queueBaseline = null`、`QueueBaseline.queueCameras = emptyList()`、`QueueCamera.snapshotUrl = null`。

#### Scenario: snake_case 來源 JSON 正確反序列化
- **WHEN** 從 Kafka `chat.response.route_payload` 或 `route.response` 收到含 `estimated_time_min`、`distance_km`、`road_names`、`speed_cameras`、`parking_suggestions`、`available_car`、`distance_m`、`speed_limit` 的 JSON
- **THEN** 反序列化後的 Kotlin 物件 SHALL 正確帶值（不為 0、不為空 list），且 `RouteResponse` / `RouteItem` 等類別 SHALL 使用 `@JsonAlias` 或等效 Jackson 機制宣告 snake_case 別名

#### Scenario: 回堵欄位 snake_case 反序列化
- **WHEN** 從 Kafka `route.response` 或 `chat.response.route_payload` 收到含 `time_breakdown`（`driving_seconds`、`signal_count`、`signal_seconds`、`queue_seconds`）、`queue_delay_min`、`queue_cameras`（元素含 `camera_id`、`traffic_level`、`consecutive_uncleared`、`penalty_min`、`penalty_seconds`、`approach_edge_id`、`snapshot_url`、`observed_at`、`approach_coordinates`，以及 `cycles` 內的 `green_start`、`green_end`、`queued_at_green_start`、`crossed_during_green`、`remaining_at_green_end`）與 `queue_baseline`（含 `edges`、`coordinates`、`polyline`、`estimated_time_min`、`estimated_time_min_without_queue`、`rerouted`、`queue_cameras`）的 JSON
- **THEN** 反序列化後的 Kotlin 物件 SHALL 正確帶值

#### Scenario: 離線鏡頭不含畫面
- **WHEN** `queue_cameras` 內的 `offline` 或 `stale` 攝影機帶 `snapshot_url: null`、`cycles: []`
- **THEN** 反序列化 SHALL 成功，`snapshotUrl` 為 `null`、`cycles` 為空，其他攝影機不受影響

#### Scenario: 舊版訊息沒有回堵欄位
- **WHEN** 收到不含 `queue_delay_min`、`queue_cameras`、`queue_baseline` 的 `route.response`
- **THEN** 反序列化 SHALL 成功，三個欄位 SHALL 為預設值；若比較物件存在但未帶 `queue_cameras`，該清單 SHALL 預設為空

#### Scenario: HTTP 回應序列化維持 camelCase
- **WHEN** main-service 把 `RouteResponse` 序列化為 HTTP 回應
- **THEN** JSON 欄位名 SHALL 為 camelCase（`estimatedTimeMin`、`distanceKm`、`timeBreakdown`、`drivingSeconds`、`signalCount`、`signalSeconds`、`queueSeconds`、`trafficLevel`、`penaltySeconds`、`approachEdgeId`、`queueDelayMin`、`queueCameras`、`queueBaseline` 等），讓前端 TypeScript 介面對齊一致
