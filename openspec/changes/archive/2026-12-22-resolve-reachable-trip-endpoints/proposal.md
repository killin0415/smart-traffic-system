## Why

聊天「西門町到松山機場」會回報查無路線，原因有兩個。第一，聊天代理讓模型自行推估地名座標，松山機場被推到跑道旁。第二，路線規劃只接「最近的道路」，即使那條路在柵門內或當下禁止通行、開不出去也照接。第二個原因也影響地址搜尋和地圖點選：Nominatim 查「松山機場」的第一筆是機場中心，同樣查無路線；西門町商圈在 17:15（徒步區時段）也一樣。

## What Changes

- 聊天代理改為只抽出地名或地址，由後端以現有的 Nominatim 模組查座標，查詢限制在服務範圍（`BBOX`）內。使用者直接給的座標照用；查不到時請使用者換個說法，不退回推估。
- `plan_optimal_route()` 在原本的搜尋全部失敗後，檢查起訖點所在道路是否與主要路網相通。不相通的那一端改接最近的相通道路，再搜尋一次。原本找得到的路線不受影響。
- `route.response` 與聊天的 `route_payload` 新增選填欄位 `endpoint_adjustments`，列出被改接的端點與距離；main-service 以 `endpointAdjustments` 轉出，前端顯示提示。

沒有 **BREAKING** 變動：新欄位有預設值，舊訊息照常處理；資料庫、路網快照與環境變數都不變。聊天代理給模型看的 `plan_route` 參數改為地名，但 MCP 的 `plan_route` 仍收座標。

## Capabilities

### New Capabilities

（無）

### Modified Capabilities

- `agent-routing-tool`：聊天代理先查地址再規劃；一併把過時的 Gemini 敘述改成現行的 DeepSeek。
- `geocoding`：`geocode_location` 可限制查詢範圍。
- `astar-routing`：起訖點所在道路不通時，改接主要路網上最近的道路。
- `kafka-messaging`、`main-service-rest-api`：新增 `endpoint_adjustments`／`endpointAdjustments`。
- `frontend-demo-app`：顯示起訖點改接提示。

## Impact

- multiagent-service：`src/agents/chat_agent.py`、`geocoding.py`、`road_snap.py`、`routing.py`、`src/mcp_servers/routing_tool.py`
- main-service：`kafka/RouteDtos.kt`
- frontend：`types/api.ts`、`components/RouteSummary.tsx`
- 不動 `src/road_rules/`：其中任何檔案改變都會使路網快照失效。
- 每次聊天規劃最多多兩次 Nominatim 查詢（間隔至少 1 秒），DeepSeek 呼叫次數不變。
