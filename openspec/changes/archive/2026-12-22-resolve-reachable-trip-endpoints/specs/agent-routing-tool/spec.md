## RENAMED Requirements

- FROM: `### Requirement: Gemini chat agent 整合`
- TO: `### Requirement: Chat agent 整合`

## MODIFIED Requirements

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
