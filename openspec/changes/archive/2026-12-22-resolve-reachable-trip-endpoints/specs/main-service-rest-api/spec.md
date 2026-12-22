## ADDED Requirements

### Requirement: 轉出起訖點改接資訊
main-service SHALL 把 `endpoint_adjustments` 以 `endpointAdjustments` 轉給前端，路線與聊天回應皆同。

#### Scenario: 收到改接資訊
- **WHEN** `route.response` 或 `chat.response.route_payload` 含有 `endpoint_adjustments`
- **THEN** HTTP 回應 SHALL 含 `endpointAdjustments`，每個元素為 `{ endpoint, latitude, longitude, distanceM }`

#### Scenario: 舊版訊息沒有此欄位
- **WHEN** 訊息不含 `endpoint_adjustments`
- **THEN** 反序列化 SHALL 成功，`endpointAdjustments` SHALL 為空陣列
