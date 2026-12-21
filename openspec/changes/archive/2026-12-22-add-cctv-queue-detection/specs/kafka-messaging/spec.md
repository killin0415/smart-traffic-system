## MODIFIED Requirements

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

## ADDED Requirements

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
