## Purpose

Defines the Kafka topic schemas, JSON message contracts, and the correlation ID request-response bridging pattern used for all inter-service communication.
## Requirements
### Requirement: Kafka topic schema 定義
系統 SHALL 定義以下 Kafka topic 及其 JSON 訊息契約：
- `chat.request`：main-service 發送的聊天請求
- `chat.response`：multiagent-service 回傳的聊天回覆
- `route.request`：路徑規劃請求
- `route.response`：路徑規劃結果
- `geocode.request`：地址查詢請求
- `geocode.response`：地址查詢結果
- `queue.event`：cctv-service 發布的路口回堵事件（event pattern，無對應 response topic；契約見「queue.event 事件契約」）

所有訊息 SHALL 以 UTF-8 JSON 序列化。所有 request 訊息 SHALL 包含 `correlation_id` 欄位（UUID 字串）作為 Kafka message key。

#### Scenario: 聊天請求訊息格式
- **WHEN** main-service 向 `chat.request` 發送訊息
- **THEN** message key SHALL 為 UUID correlation ID，value SHALL 為 JSON，包含 `correlation_id`（string）、`session_id`（string）、`content`（string）

#### Scenario: 聊天回應訊息格式
- **WHEN** multiagent-service 向 `chat.response` 發送訊息
- **THEN** message key SHALL 為原始請求的相同 correlation ID，value SHALL 為 JSON，包含：
  - `correlation_id`（string，必填）
  - `reply`（string，必填）— DeepSeek chat agent 回覆的自然語言訊息
  - `suggested_actions`（string 陣列，必填）— 即使空陣列也要存在
  - `route_payload`（object，可選）— 當 agent 判斷使用者表達路線意圖時帶入；其 schema 為 `{ "routes": [...], "queue_baseline"?: object | null, "error"?: string }`，`routes` 元素與 `queue_baseline` 結構同 `route.response`，**不包含** `correlation_id`（chat.response 自身已帶）；無路線意圖時 SHALL 為 `null` 或省略此欄位
- **AND** 若 `route_payload` 缺失或為 `null`，下游消費者（main-service）SHALL 視為「純文字回覆」處理

#### Scenario: 路徑請求訊息格式
- **WHEN** main-service 向 `route.request` 發送訊息
- **THEN** message value SHALL 為 JSON，包含 `correlation_id`（string，必填）、`origin_lat`（float，必填）、`origin_lng`（float，必填）、`dest_lat`（float，必填）、`dest_lng`（float，必填）、`top_k`（integer，可選，預設 3）

#### Scenario: 路徑回應訊息格式
- **WHEN** multiagent-service 向 `route.response` 發送訊息
- **THEN** message value SHALL 為 JSON，至少包含：
  - `correlation_id`（string，必填）
  - `routes`（array，必填，可為空陣列）— 每個元素為 `{ path: int[], edges: int[], coordinates: float[][], polyline: float[][], road_names: string[], estimated_time_min: float, distance_km: float, speed_cameras: object[], parking_suggestions: object[], parking_status?: "ok" | "none_nearby" | "unavailable" | null, time_breakdown?: object | null, queue_delay_min?: float, queue_cameras?: object[] }`，其中 `coordinates` 元素為路徑 node 的 `[lat, lng]`，`polyline` 為含 edge 幾何的完整道路形狀（`[lat, lng]` 陣列，可為空陣列），`parking_status` 只在第一條路線帶值，`estimated_time_min` 已包含 `queue_delay_min`，`speed_cameras` 元素為 `{ latitude: float, longitude: float, direction?: string, speed_limit: int, address?: string }`，`parking_suggestions` 元素為 `{ id: int, name?: string, address?: string, available_car: int, distance_m: float }`。
  - `queue_baseline`（object 或 `null`，舊版可缺）— 受回堵影響的原路線，結構為 `{ edges: int[], coordinates: float[][], polyline: float[][], estimated_time_min: float, estimated_time_min_without_queue: float, rerouted: bool, queue_cameras: object[] }`。`queue_cameras` 為原路線上 `moderate` 或 `heavy` 的攝影機，非建議路線的額外加成。
  - `error`（string，可選）— 失敗時帶入錯誤描述（例如 `"could not snap origin/destination to graph"` / `"no path found between origin and destination"` / `"service not ready: graph/runtime uninitialised"`）
- **AND** 每條路線 SHALL 有 `time_breakdown`：`{ driving_seconds: float, signal_count: int, signal_seconds: float, queue_seconds: float }`；為 `estimated_time_min` 已含的行駛、途中號誌與 CCTV 明細。舊訊息缺值時視為 `null`、不可由總時間猜測。
- **AND** 兩處 `queue_cameras` 的元素皆為 `{ camera_id: string, name: string, latitude: float, longitude: float, state: "clear" | "queued" | "congested" | "offline" | "stale", traffic_level?: "light" | "moderate" | "heavy" | null, consecutive_uncleared: int, penalty_min: float, penalty_seconds?: float | null, approach_edge_id?: int | null, cycles: object[], snapshot_url: string | null, observed_at: string, approach_coordinates: float[][] }`。`cycles` 元素結構同 `queue.event.cycles`，`approach_edge_id`、`approach_coordinates` 為該路線實際經過的進入路段 ID 與幾何，`penalty_seconds` 為該路段實際貢獻（毫秒精度，舊訊息缺兩個新欄位時以 `null` 處理）。`traffic_level` 由消費端推算（非事件欄位），舊訊息可缺；`offline` 或 `stale` 時 `traffic_level=null`、`cycles=[]`、`snapshot_url=null`、連續數、`penalty_min` 與 `penalty_seconds` 為 0。
- **AND** 新版 multiagent-service SHALL 在每條路線輸出 `queue_delay_min`、`queue_cameras`（預設 `0`、`[]`），且在成功與錯誤回應頂層均輸出 `queue_baseline`（無比較時為 `null`）
- **AND** 成功時 `error` SHALL 不存在或為 `null`；失敗時 `routes` SHALL 為空陣列
- **AND** `queue_delay_min` 缺少時消費端 SHALL 視為 `0`，`queue_cameras` 缺少時 SHALL 視為空陣列，`queue_baseline` 缺少時 SHALL 視為 `null`（相容本欄位加入前的訊息）；舊比較物件省略 `queue_cameras` 時亦視為空陣列

#### Scenario: Geocode 請求訊息格式
- **WHEN** main-service 向 `geocode.request` 發送訊息
- **THEN** message key SHALL 為 UUID correlation ID，value SHALL 為 JSON，包含：
  - `correlation_id`（string，必填）
  - `query`（string，必填）— 使用者輸入的原始字串
  - `city_hint`（string，可選）— 例如 `"台北"`；缺失或 null 時 multiagent SHALL 不附加任何 city 後綴
  - `limit`（integer，可選，預設 5、上限 10）

#### Scenario: Geocode 回應訊息格式
- **WHEN** multiagent-service 向 `geocode.response` 發送訊息
- **THEN** message key SHALL 為原始請求的相同 correlation ID，value SHALL 為 JSON，至少包含：
  - `correlation_id`（string，必填）
  - `results`（array，必填，可為空陣列）— 每個元素為 `{ latitude: float, longitude: float, display_name: string }`
  - `error`（string，可選）— 例如 `"upstream nominatim error"`、`"rate limited"`
- **AND** 成功時 `error` SHALL 不存在或為 `null`；上游錯誤時 `results` SHALL 為空陣列

### Requirement: Topic naming and pattern conventions
為了讓未來其他微服務能穩定接入，系統 SHALL 對 Kafka topic 命名與互動 pattern 採取統一約定。

#### Scenario: Topic 命名格式
- **WHEN** 任何服務新增一個 Kafka topic
- **THEN** topic 名稱 SHALL 遵循 `<domain>.<verb>` 格式（例如 `chat.request`、`route.response`、`parking.alert`、`incident.event`）
- **AND** `domain` SHALL 為單一語意領域、`verb` SHALL 表達訊息意圖（`request` / `response` / `event` / `alert` 等）

#### Scenario: Request/response pattern
- **WHEN** topic 命名為 `<domain>.request` 或 `<domain>.response`
- **THEN** 訊息 value SHALL 必填 `correlation_id`（UUID string）；request 與其對應 response SHALL 共用同一個 `correlation_id`
- **AND** request topic 與 response topic SHALL 成對存在（每個 `<domain>.request` 都對應一個 `<domain>.response`）
- **AND** 呼叫端 SHALL 假定 producer→consumer→producer 的同步等待語意（caller 等回覆，主流程 timeout 為 30 秒）

#### Scenario: Event pattern (fire-and-forget)
- **WHEN** topic 命名為 `<domain>.event`、`<domain>.alert`、`<domain>.metrics` 或其他非 request/response 動詞
- **THEN** producer SHALL NOT 期待對應 response topic 回覆
- **AND** 訊息 value MAY 帶 `correlation_id`（用於分散式 tracing），但非必填
- **AND** consumer 端 SHALL 假定可能收到重複訊息（at-least-once）並自行做 idempotent 處理

#### Scenario: Envelope 約定
- **WHEN** 任何 topic 上的訊息
- **THEN** value SHALL 為 UTF-8 JSON
- **AND** SHALL 至少包含 schema 中定義的欄位
- **AND** 額外欄位 SHALL 被消費端忽略（forward-compatible）

### Requirement: Inbound topic registry extensibility
multiagent-service 的 Kafka consumer SHALL 採用 registry pattern 註冊 topic handler，且訂閱清單 SHALL 可由環境變數設定，讓新微服務能在不改 dispatcher 結構的前提下接入。

#### Scenario: 訂閱清單由 env var 控制
- **WHEN** multiagent-service 啟動 Kafka consumer
- **THEN** SHALL 讀取環境變數 `KAFKA_SUBSCRIBE_TOPICS`（comma-separated topic 名稱），訂閱該清單上的 topics
- **AND** 若 `KAFKA_SUBSCRIBE_TOPICS` 未設定、為空字串、或全為空白，SHALL 使用預設清單 `chat.request,route.request,geocode.request`
- **AND** 個別 topic 名稱前後空白 SHALL 被 trim 掉；逗號分隔後產生的空 token SHALL 被忽略

#### Scenario: Handler registry 註冊
- **WHEN** 程式碼新增一個 topic handler
- **THEN** SHALL 在 `TOPIC_HANDLERS` dict（key=topic 名稱、value=handler callable）登錄一筆對應，無需修改 dispatcher 主迴圈

#### Scenario: 已訂閱但無 handler 的 topic
- **WHEN** consumer 收到 `KAFKA_SUBSCRIBE_TOPICS` 內、但 `TOPIC_HANDLERS` 找不到對應 handler 的訊息
- **THEN** SHALL log WARN（含 topic 名稱與 message key）並跳過該訊息，不 crash 整個 consumer

#### Scenario: 訊息 JSON 解析失敗
- **WHEN** 一筆訊息 value 無法解析為 JSON
- **THEN** SHALL log ERROR（含原始 bytes 摘要）並跳過該訊息，不影響後續訊息消費

#### Scenario: Handler 拋例外
- **WHEN** 任何 handler 在處理訊息時拋出未捕捉例外
- **THEN** SHALL log ERROR（含 stack trace、topic、key）並跳過該訊息，不影響 consumer loop 繼續運轉

### Requirement: Correlation ID request-response 橋接
main-service SHALL 實作 correlation ID 機制，在非同步 Kafka topic 上橋接同步 HTTP 請求。本機制 SHALL 適用於所有 `<domain>.request` ↔ `<domain>.response` topic 對（chat / route / geocode 等）。

#### Scenario: 成功的 request-response 循環
- **WHEN** 客戶端發送 `POST /api/v1/chat/message`、`POST /api/v1/route`、`GET /api/v1/geocode` 任一端點
- **THEN** main-service SHALL 產生 UUID correlation ID、向對應 `<domain>.request` topic 發送訊息、等待對應 `<domain>.response` 上配對的回應（透過 correlation ID 配對）、並以 HTTP JSON 回傳結果

#### Scenario: 請求超時
- **WHEN** 客戶端發送任一 request 端點且 30 秒內未收到對應 response
- **THEN** main-service SHALL 回傳 HTTP 504 Gateway Timeout 及錯誤訊息

#### Scenario: 併發請求
- **WHEN** 多個 HTTP 請求同時在進行中（跨 chat / route / geocode）
- **THEN** 每個請求 SHALL 透過其唯一 correlation ID 獨立關聯，且 SHALL NOT 干擾其他等待中的請求

### Requirement: gRPC 移除
系統 SHALL NOT 包含任何 gRPC 依賴、proto 檔案、生成碼或 gRPC server/client 基礎設施。

#### Scenario: agent-service 依賴中無 gRPC
- **WHEN** 檢查 multiagent-service 的 `pyproject.toml`
- **THEN** SHALL 不存在 `grpcio` 或 `grpcio-tools` 依賴

#### Scenario: main-service 依賴中無 gRPC
- **WHEN** 檢查 main-service 的 `build.gradle.kts`
- **THEN** SHALL 不存在 `io.grpc` 或 `com.google.protobuf` 依賴，且無 `protobuf` plugin

#### Scenario: 專案中無 proto 檔案
- **WHEN** 在整個 repository 中搜尋 `.proto` 檔案
- **THEN** SHALL 找到零個結果

### Requirement: Configurable multiagent Kafka producer broker
multiagent-service 的 Kafka response producer SHALL 使用 `KAFKA_BOOTSTRAP_SERVERS` 作為 broker address 設定來源，並在未設定時預設為 `localhost:9092`。

#### Scenario: Docker broker override is honored
- **WHEN** multiagent-service 啟動時環境變數 `KAFKA_BOOTSTRAP_SERVERS` 設為 `kafka:29092`
- **THEN** Kafka producer SHALL 使用 `kafka:29092` 建立 producer client
- **AND** `chat.response`、`route.response`、`geocode.response` SHALL publish 到該 broker

#### Scenario: Local development default is preserved
- **WHEN** `KAFKA_BOOTSTRAP_SERVERS` 未設定
- **THEN** Kafka producer SHALL 使用 `localhost:9092` 作為預設 broker

#### Scenario: Consumer and producer share broker contract
- **WHEN** multiagent-service 同時 consume request topic 並 publish response topic
- **THEN** consumer 與 producer SHALL 讀取相同的 `KAFKA_BOOTSTRAP_SERVERS` contract
- **AND** response publishing path SHALL NOT hard-code a different broker address

### Requirement: queue.event 事件契約
cctv-service SHALL 以 `camera_id` 為 Kafka message key，value 為含以下 **13 個必填欄位**的 UTF-8 JSON。允許 `null` 的欄位仍須存在。所有數值必須有限，不接受布林值冒充數值；時間均為帶時區的 ISO 8601 UTC。
- `camera_id`（string）— 非空 TDX `CCTVID`，與 key 完全一致，可作單一路徑段（不得含空白、`/`、`\`、`?`、`#`、`%` 或為 `.`、`..`）。
- `name`（string）— 去除前後空白後非空。
- `latitude`、`longitude`（number）— 路口座標，各在 `[-90, 90]`、`[-180, 180]`。
- `approach_bearing_deg`（number）— 0 為正北、順時針，範圍 `[0, 360)`。
- `state`（string）— `clear`、`queued`、`congested`、`offline` 之一；`stale` 僅為消費端狀態。
- `consecutive_uncleared`（int）— `clear`、`offline` 為 0，`queued` 為 1，`congested` 至少為 2。
- `cycle_length_s`（number 或 `null`）— 連續週期的綠燈起點間隔（影片時間，正秒數）；沒有連續前值或已離線時為 `null`。正常 `congested` 必有實測值；消費端對 `null` 的防禦性處理見 `queue-aware-routing`。
- `cycles`（array）— 由舊到新，`clear` 或 `queued` 只含本輪（`uncleared` 分別為 `false` 或 `true`），`congested` 含最近兩個連續 `uncleared=true` 的週期，`offline` 為 `[]`。
- `snapshot_url`（string 或 `null`）— 週期事件必須恰為 `/cctv/cameras/{camera_id}/snapshot.jpg`（代入同一 ID，不含查詢參數）；`offline` 必須為 `null`。
- `observed_at`（string）— 週期事件為最後一輪 `green_end`，離線事件為來源結束時間。同鏡頭不同事件嚴格遞增，時間精度相同時後者順延一個最小刻度，重送保留原值。
- `reason`（string 或 `null`）— 僅 `offline` 取 `camera_not_responding`、`rate_limited`、`poll_timeout`、`stream_open_failed`、`frame_timeout`、`segment_ended`、`stopped` 之一，其他狀態為 `null`。
- `source`（string）— `replay` 或 `live`，離線時指結束或啟動失敗的來源，不能是 `idle`。

每筆 `cycles` SHALL 含 `{ green_start: string, green_end: string, queued_at_green_start: int, crossed_during_green: int, remaining_at_green_end: int, uncleared: bool }`。起訖為處理時的牆上時間，`green_start < green_end` 且週期不可重疊。三項車數 SHALL 為非負整數，通過數加剩餘數等於原車列數；原車列為 0 時 `uncleared` 為 `false`。

#### Scenario: 週期事件
- **WHEN** cctv-service 完成一個週期的判讀
- **THEN** 訊息 SHALL 含全部欄位，`state` 為 `clear`、`queued` 或 `congested`，`reason` 為 `null`，`cycles` 與狀態一致，SHALL NOT 留有重置前的紀錄

#### Scenario: 來源結束事件
- **WHEN** cctv-service 的影像來源結束（中斷、被停止，或即時擷取正常結束）
- **THEN** 訊息 SHALL 為 `state = "offline"`、`consecutive_uncleared = 0`、`cycle_length_s = null`、`cycles = []`、`snapshot_url = null`、`reason` 為實際結束原因

#### Scenario: 重複事件
- **WHEN** 消費端收到同一 `camera_id`、相同 `observed_at` 的事件兩次
- **THEN** 消費端 SHALL 以 idempotent 方式處理，結果 SHALL 與只收到一次相同

#### Scenario: 事件不使用請求期限
- **WHEN** `queue.event` 的 Kafka record timestamp 已超過請求 TTL，但 `observed_at` 仍有效且晚於同鏡頭已處理的事件
- **THEN** dispatcher SHALL 交給 handler，傳入 `deadline=None`，由事件時間決定新舊，SHALL NOT 發送對應 response

### Requirement: 路線回應附帶起訖點改接資訊
`route.response` 與 `chat.response.route_payload` 的頂層 SHALL 可包含 `endpoint_adjustments`，列出被改接的端點。

#### Scenario: 有端點被改接
- **WHEN** 規劃時改接了起點或終點
- **THEN** `endpoint_adjustments` SHALL 為陣列，每個元素為 `{ endpoint: "origin" | "destination", latitude: float, longitude: float, distance_m: int }`

#### Scenario: 沒有改接或舊版訊息
- **WHEN** 沒有端點被改接
- **THEN** 新版 multiagent-service SHALL 輸出 `[]`
- **AND** 欄位缺少時消費端 SHALL 視為空陣列
