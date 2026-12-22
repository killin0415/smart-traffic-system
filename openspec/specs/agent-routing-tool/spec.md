## Purpose

定義 multiagent-service 透過 MCP server 暴露 `plan_route` tool、DeepSeek chat agent 整合、以及 chat handler 把 agent 結果回送 `chat.response` 的需求規範，讓使用者的自然語言訊息能被自動辨識為路線意圖並回傳結構化路徑。
## Requirements
### Requirement: Routing MCP tool 暴露
multiagent-service SHALL 透過 MCP server 暴露名為 `plan_route` 的 tool，包裝 `plan_optimal_route()` 函數，提供 Pydantic-validated 的 input/output schema。

#### Scenario: tool 註冊
- **WHEN** multiagent-service 啟動
- **THEN** SHALL 在記憶體中初始化一個 MCP server 並註冊 `plan_route` tool
- **AND** tool 的 input schema SHALL 為 `PlanRouteInput { origin_lat: float, origin_lng: float, dest_lat: float, dest_lng: float, top_k: int = 3 }`
- **AND** tool 的 output schema SHALL 對齊 `RouteResponse`，每筆 route 包含 `path: list[int]`、`edges: list[int]`、`road_names: list[str]`、`estimated_time_min: float`、`distance_km: float`、`speed_cameras: list[dict]`

#### Scenario: 成功呼叫 plan_route tool
- **WHEN** 帶入合法 origin/dest 座標呼叫 `plan_route`
- **THEN** tool SHALL 透過 in-memory RoadGraph 與 async session 呼叫 `plan_optimal_route`
- **AND** SHALL 回傳序列化後的 `{ "routes": [...] }` JSON

#### Scenario: 起終點無法 snap 到 graph
- **WHEN** origin 或 dest 座標距離所有 graph node 都太遠
- **THEN** tool SHALL 回傳 `{ "routes": [], "error": "could not snap origin/destination to graph" }` 而不拋例外

#### Scenario: 找不到路徑
- **WHEN** origin 與 dest 在路網上不連通
- **THEN** tool SHALL 回傳 `{ "routes": [], "error": "no path found between origin and destination" }`

### Requirement: Chat handler 整合 agent
`handle_chat_request` SHALL 把訊息交給 chat agent 處理，並把 agent 的結果送回 `chat.response`。

#### Scenario: 路線意圖訊息流
- **WHEN** Kafka topic `chat.request` 收到一筆訊息且 agent 判定為路線意圖
- **THEN** `handle_chat_request` SHALL 呼叫 chat agent、把 agent 的 `reply` 寫入 `chat.response.reply`、把 `route_payload` 寫入 `chat.response.route_payload`、`suggested_actions` 維持原有提示

#### Scenario: 非路線意圖訊息流
- **WHEN** agent 判定訊息與路線無關
- **THEN** `chat.response.route_payload` SHALL 為 `null`（或省略），`reply` 為 agent 的自然語言回覆

#### Scenario: Routing tool 未 ready
- **WHEN** RoadGraph / session_factory 尚未透過 `kafka_runtime.set_runtime` 注入
- **THEN** agent 偵測到 `plan_route` 不可用時 SHALL 回覆「服務啟動中」訊息，並 log WARNING

### Requirement: Chat agent 整合
multiagent-service SHALL 以 DeepSeek 的 OpenAI-compatible API 建立 chat agent，自動辨識使用者的路線規劃意圖，查出地點座標後透過 `plan_route` 取得結果。座標 SHALL 來自 geocoding 模組或使用者直接提供的數字，SHALL NOT 要求模型推估。

#### Scenario: 使用者表達路線意圖
- **WHEN** chat 訊息明顯表達「從 A 到 B 規劃路線」之類的意圖（自然語言）
- **THEN** agent SHALL 經由 tool-calling 取得 `origin` 與 `destination` 兩個地名或地址字串，各自以 `geocode_location` 查詢並採用第一筆結果，再以座標呼叫 `plan_route`
- **AND** 查詢 SHALL 限制在 `BBOX` 設定的服務範圍內
- **AND** agent SHALL 回傳一個包含 `reply`（自然語言）與 `route_payload`（`plan_route` 的原始回傳，dict）的結果物件

#### Scenario: 使用者直接提供座標
- **WHEN** `origin` 或 `destination` 是「緯度,經度」格式
- **THEN** agent SHALL 直接使用該座標，不呼叫 geocoding

#### Scenario: 找不到地點
- **WHEN** 起點或終點查不到結果，或地址服務沒有回應
- **THEN** agent SHALL NOT 呼叫 `plan_route`，並把找不到的地名交給模型，讓回覆請使用者換個說法
- **AND** `route_payload` SHALL 為 `None`

#### Scenario: 起訖點被改接
- **WHEN** `plan_route` 的結果含有 `endpoint_adjustments`
- **THEN** 交給模型的摘要 SHALL 包含改接的端點與距離，讓回覆說明已改到最近可到達的道路

#### Scenario: 使用者非路線意圖
- **WHEN** chat 訊息與路線無關（例如打招呼、問天氣）
- **THEN** agent SHALL 直接以自然語言回覆且 `route_payload = None`

#### Scenario: DEEPSEEK_API_KEY 未設定
- **WHEN** 環境變數 `DEEPSEEK_API_KEY` 不存在
- **THEN** agent SHALL fallback 為原 stub 回覆「AI 推論功能尚未啟用」並 log WARNING，不阻擋 service 啟動

#### Scenario: DeepSeek API 故障或逾時
- **WHEN** DeepSeek API 呼叫失敗，或單次呼叫超過 `DEEPSEEK_TIMEOUT_SECONDS`（預設 30 秒）
- **THEN** agent SHALL 回傳通用錯誤訊息（例如「目前服務忙線，請稍後再試」），且 `route_payload = None`，並記錄 ERROR log
