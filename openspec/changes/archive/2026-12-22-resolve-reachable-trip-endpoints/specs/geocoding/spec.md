## MODIFIED Requirements

### Requirement: Nominatim API 整合
系統 SHALL 使用 OpenStreetMap Nominatim API 作為 geocoding 後端。

#### Scenario: API 呼叫格式
- **WHEN** 發送 geocode 請求
- **THEN** SHALL 向 `https://nominatim.openstreetmap.org/search` 發送 GET 請求
- **AND** 參數 SHALL 包含 `q`（查詢字串）、`format=json`、`limit`（與呼叫端 `limit` 對應，clamp 至 10）
- **AND** 呼叫端傳入 `viewbox` 時 SHALL 一併送出 `viewbox` 與 `bounded=1`，只取範圍內的結果；未傳時 SHALL NOT 送出這兩個參數
- **AND** request header SHALL 包含自定義 User-Agent 以遵守 Nominatim 使用條款

#### Scenario: API 失敗
- **WHEN** Nominatim API 回傳錯誤或逾時
- **THEN** SHALL 記錄 error log 並回傳空 list

### Requirement: 預設 city_hint 由呼叫端決定
geocoding 模組 SHALL NOT 在內部硬編任何預設 city 字串；是否附加 city、附加哪個 city 完全由呼叫端透過 `city_hint` 參數決定。查詢範圍同樣由呼叫端透過 `viewbox` 決定。

#### Scenario: 函數簽名
- **WHEN** 檢查 `agents/geocoding.py` 的 `geocode_location` 函數
- **THEN** 簽名 SHALL 為 `geocode_location(query: str, city_hint: str | None = None, limit: int = 5, viewbox: str | None = None) -> list[dict]`
- **AND** 函數內部 SHALL NOT 出現任何寫死的 city 字串（例如 `"高雄"`、`"台北"`）作為自動附加邏輯

#### Scenario: 既有測試
- **WHEN** 執行 `uv run pytest tests/test_geocoding.py`
- **THEN** 所有測試 SHALL 通過
- **AND** 既有「自動附加『高雄』」相關斷言 SHALL 已被移除或改為驗證 `city_hint` 行為
