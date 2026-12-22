## ADDED Requirements

### Requirement: 路線回應附帶起訖點改接資訊
`route.response` 與 `chat.response.route_payload` 的頂層 SHALL 可包含 `endpoint_adjustments`，列出被改接的端點。

#### Scenario: 有端點被改接
- **WHEN** 規劃時改接了起點或終點
- **THEN** `endpoint_adjustments` SHALL 為陣列，每個元素為 `{ endpoint: "origin" | "destination", latitude: float, longitude: float, distance_m: int }`

#### Scenario: 沒有改接或舊版訊息
- **WHEN** 沒有端點被改接
- **THEN** 新版 multiagent-service SHALL 輸出 `[]`
- **AND** 欄位缺少時消費端 SHALL 視為空陣列
