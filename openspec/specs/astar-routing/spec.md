## Purpose

定義 multiagent-service 如何載入路網、將起訖座標投影到可行駛的道路幾何，並以 A* 演算法在遵守小客車轉向限制下，根據路段的動態權重搜尋最佳路線與替代路線。規劃結果包含各路線的預估車程、距離及沿途測速照相機資訊。
## Requirements
### Requirement: In-memory 路網圖載入
multiagent-service 啟動時 SHALL 從 DB 載入所有 TrafficNode 與 TrafficEdge，建構 in-memory adjacency dict。

#### Scenario: 成功載入路網圖
- **WHEN** multiagent-service 啟動且 DB 中存在路網資料
- **THEN** SHALL 建構 `graph: dict[int, list[tuple[int, int, float]]]`，其中 key 為 node_id，value 為 `(neighbor_id, edge_id, dynamic_weight)` 的列表
- **AND** 初始 dynamic_weight SHALL 等於 `base_weight`

#### Scenario: DB 無路網資料
- **WHEN** multiagent-service 啟動且 DB 中無 TrafficNode 資料
- **THEN** SHALL 記錄 warning log 並建構空 graph，路徑規劃請求 SHALL 回傳錯誤訊息

### Requirement: A* 路徑搜尋演算法
系統 SHALL 在遵守小客車規則的狀態空間中搜尋，使用 haversine 直線距離除以涵蓋動態速度的上界作為可採納 heuristic。

#### Scenario: 找到最短路徑
- **WHEN** 不同來向抵達同一節點而較便宜的來向不能轉入目標道路
- **THEN** A* SHALL 保留可以完成路徑的合法狀態，回傳搜尋範圍內最低成本合法路徑與總 cost（小時）

#### Scenario: 無可達路徑
- **WHEN** 考慮規則後無可達路徑
- **THEN** A* SHALL 回傳 None 或空路徑，不以額外時間換取違規

### Requirement: Snap to graph
正式規劃 SHALL 將 GPS 投影到最近可供汽車使用的有向道路幾何，不以較高 degree 的遠處路口取代合法位置。

#### Scenario: 巷內起訖與單行
- **WHEN** 最近的道路位在巷內或有方向性
- **THEN** SHALL 依實際折線位置與可行方向進出，雙向道路可選合法方向，恰在端點可使用該路口，不可因無解換至別側道路

#### Scenario: 同路段與路口相鄰
- **WHEN** 兩點在同一路段或僅使用首尾部分路段
- **THEN** SHALL 依實走比例計長、計行駛時間並裁切 polyline，保留真實道路 ID；禁止逆行、首尾規避禁轉或收取未到達進口的 CCTV 加時。`coordinates` 對應實體節點，聊天標記以裁切後的 polyline 優先。實際重訪進口每次各收一次，同次多鏡頭只收最大值。

#### Scenario: 路網為空
- **WHEN** 路網為空、沒有可用道路或超出最大配對距離
- **THEN** SHALL 回傳錯誤而非任意選點

### Requirement: Penalty-based top-K 路徑
系統 SHALL 採用 penalty-based re-run 策略，在相同限制下回傳最多 K 條不同合法路線。

#### Scenario: 成功回傳多條路徑
- **WHEN** 要求備選、擴大 bbox 或生成無 CCTV 對照
- **THEN** SHALL 使用同一組可用道路、轉向限制及起訖；top-K 既用路段乘 3.0 搜尋替代，按不含替代倍率的真實成本升冪排序
- **AND** 行駛、途中號誌預設每節點 20 秒及既有方向性 CCTV 加時的明細 SHALL 與搜尋和 ETA 一致，不因對照而重複收費

#### Scenario: 可用路徑不足 K 條
- **WHEN** 只有不足 K 條不同合法路徑
- **THEN** SHALL 只回傳找到的合法路徑，不補空或放寬禁令

### Requirement: 動態 weight 更新
系統 SHALL 支援外部模組（Traffic Agent）動態更新 in-memory graph 的 edge weight。

#### Scenario: 更新單一 edge weight
- **WHEN** Traffic Agent 提供 edge_id 與新的 congestion_factor
- **THEN** SHALL 更新 graph 中對應 edge 的 dynamic_weight 為 `base_weight × congestion_factor`
- **AND** 後續 A* 查詢 SHALL 使用更新後的 weight

### Requirement: 路徑結果附帶測速照相機
路徑規劃結果 SHALL 包含沿途的測速照相機資訊。

#### Scenario: 路徑經過有測速照相機的 edge
- **WHEN** A* 回傳的路徑包含某條 edge，且該 edge 上有關聯的 SpeedCamera 紀錄
- **THEN** 路徑結果 SHALL 附帶該相機的 latitude、longitude、direction、speed_limit、address

#### Scenario: 路徑無測速照相機
- **WHEN** A* 回傳的路徑沿途無任何 SpeedCamera 紀錄
- **THEN** 路徑結果的 speed_cameras 清單 SHALL 為空陣列

### Requirement: 路徑規劃完整回應格式
`plan_optimal_route()` SHALL 回傳結構化的路徑規劃結果。

#### Scenario: 成功回傳路徑規劃
- **WHEN** 給定有效的起點與終點座標
- **THEN** SHALL 回傳 JSON 結構包含 `routes` 陣列，每條路徑包含 `path`（node 序列）、`edges`（edge 序列）、`road_names`（途經路名）、`estimated_time_min`（預估分鐘數）、`distance_km`（總距離）、`speed_cameras`（沿途測速照相機）

