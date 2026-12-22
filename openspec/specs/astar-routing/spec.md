## Purpose

定義 multiagent-service 如何載入路網、將起訖座標投影到可行駛的道路幾何，並以 A* 演算法在遵守小客車轉向限制下，根據路段的動態權重搜尋最佳路線與替代路線。規劃結果包含各路線的預估車程、距離及沿途測速照相機資訊。
## Requirements
### Requirement: In-memory 路網圖載入
multiagent-service 啟動時 SHALL 從 DB 載入 TrafficNode、TrafficEdge（含道路幾何）與已發布的汽車轉向規則，建構 in-memory 有向 adjacency 與反向 adjacency。

#### Scenario: 成功載入路網圖
- **WHEN** multiagent-service 啟動且 DB 中存在路網資料
- **THEN** SHALL 建構 `graph.adjacency: dict[int, list[tuple[int, int, float]]]`，key 為 node_id，value 為 `(neighbor_id, edge_id, dynamic_weight)` 的列表；每筆 `traffic_edge` 只代表一個行駛方向，SHALL NOT 另外補反向連線
- **AND** 載入時 dynamic_weight 為 0，SHALL 在接受請求前由 WeightProvider 寫入實際值，SHALL NOT 讀取 `traffic_edge.base_weight`（該欄位已移除）

#### Scenario: 略過汽車不可走的道路
- **WHEN** 某筆 edge 的 `road_class` 不在汽車道路白名單
- **THEN** SHALL 不放入 graph，並在 log 記下各類別略過的數量

#### Scenario: DB 無路網資料
- **WHEN** multiagent-service 啟動且 DB 中沒有節點或路段
- **THEN** SHALL 中止啟動並提示執行 data-init，SHALL NOT 以空路網對外服務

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
- **THEN** SHALL 依實際折線位置與可行方向進出，雙向道路可選合法方向，恰在端點可使用該路口，不可因無解換至別側道路；唯一例外是該端道路與主要路網不相通，依「起訖點改接主要路網」處理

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
系統 SHALL 由 WeightProvider 提供路段的基礎行駛時間；A* 只使用 graph 中的 dynamic weight，不直接讀取速限或資料庫欄位。

#### Scenario: 寫入基礎行駛時間
- **WHEN** `TaipeiWeightProvider.apply_to_graph(graph)` 完成
- **THEN** 每條 edge 的權重 SHALL 為 `length_km / max(speed_kmh, 5.0)` 小時，且 adjacency 與 reverse adjacency 一致
- **AND** 後續 A* 查詢 SHALL 使用更新後的權重

#### Scenario: 基礎時間不等於最終權重
- **WHEN** 該路段有生效中的 CCTV 回堵加時
- **THEN** 上述數值 SHALL 只作為內層基礎行駛時間，最終權重依 `queue-aware-routing`「回堵通行時間加成」再加上該路段的加時

#### Scenario: 啟動時先套一次 weight
- **WHEN** lifespan 完成 `RoadGraph.from_db()`
- **THEN** SHALL 在開始處理 Kafka 請求前執行一次 `rebuild()` 與 `apply_to_graph()`，避免第一個請求使用未初始化的權重

### Requirement: 路徑結果附帶測速照相機
路徑規劃結果 SHALL 包含沿途的測速照相機資訊。

#### Scenario: 路徑經過有測速照相機的 edge
- **WHEN** A* 回傳的路徑包含某條 edge，且該 edge 上有關聯的 SpeedCamera 紀錄
- **THEN** 路徑結果 SHALL 附帶該相機的 latitude、longitude、direction、speed_limit、address

#### Scenario: 路徑無測速照相機
- **WHEN** A* 回傳的路徑沿途無任何 SpeedCamera 紀錄
- **THEN** 路徑結果的 speed_cameras 清單 SHALL 為空陣列

### Requirement: 路徑規劃完整回應格式
`plan_optimal_route()` SHALL 回傳結構化的路徑規劃結果，包含路徑、預估時間、沿途測速相機與終點附近停車場。

#### Scenario: 成功回傳路徑規劃
- **WHEN** 給定有效的起點與終點座標
- **THEN** SHALL 回傳 `routes` 陣列，每條路徑包含 `path`、`edges`、`coordinates`、`polyline`、`road_names`、`estimated_time_min`、`distance_km`、`speed_cameras`、`parking_suggestions` 與 `parking_status`
- **AND** 時間明細與回堵欄位 SHALL 依 `queue-aware-routing`「路線結果附帶回堵資訊」提供

#### Scenario: 停車建議只附在最佳路徑
- **WHEN** A* 回傳 K 條路徑
- **THEN** 只有 `routes[0]` SHALL 查詢並附上 `parking_suggestions` 與 `parking_status`
- **AND** `routes[1..]` 的 `parking_suggestions` SHALL 為 `[]`、`parking_status` SHALL 為 `null`

#### Scenario: 沒有停車建議時說明原因
- **WHEN** 終點附近沒有可推薦的停車場
- **THEN** `parking_suggestions` SHALL 為 `[]`（不是 null 或缺欄位），`parking_status` SHALL 為 `none_nearby`（有新鮮資料但沒有合適停車場）或 `unavailable`（沒有新鮮資料或查詢失敗）
- **AND** 停車查詢失敗 SHALL NOT 使路線規劃失敗

#### Scenario: 規劃發生未預期錯誤
- **WHEN** 規劃過程拋出例外（例如資料庫錯誤）
- **THEN** 回應 SHALL 為空的 `routes` 與 `error = "routing failed: internal error"`，細節只寫入 log，SHALL NOT 把 SQL 或例外原文傳給使用者

### Requirement: A* 搜尋範圍限制
A* SHALL 支援以起訖點計算的矩形範圍限制搜尋，並在找不到路徑時逐步放寬。

#### Scenario: compute_search_bbox 公式
- **WHEN** 給定起點、終點、`padding_ratio` 與 `min_padding_km`
- **THEN** SHALL 以 `max(直線距離 × padding_ratio, min_padding_km)` 公里向四周外擴起訖點的外接矩形，經度方向依平均緯度換算

#### Scenario: 跳過範圍外的節點
- **WHEN** A* 展開鄰居且提供了 `search_box`
- **THEN** 範圍外的鄰居 SHALL 不放入 open heap；`search_box=None` 時 SHALL 搜尋全圖

#### Scenario: 逐步放寬
- **WHEN** 以 `padding_ratio=0.3`、`min_padding_km=2` 找不到任何路徑
- **THEN** SHALL 依序改用 `0.6` 與 `6` 公里、再改為不限範圍重試，全部失敗後依「起訖點改接主要路網」處理，仍無解才回傳 `no path found between origin and destination`

### Requirement: plan_optimal_route 參數
`plan_optimal_route()` SHALL 接受 weight_provider 與 optional user_id，user_id 供日後個人化使用。

#### Scenario: 函式簽章
- **WHEN** 檢查 `plan_optimal_route` 簽章
- **THEN** SHALL 為 `async def plan_optimal_route(session, graph, weight_provider, origin_lat, origin_lng, dest_lat, dest_lng, user_id: str | None = None, k: int = 3)`

#### Scenario: 提供 user_id
- **WHEN** 呼叫時 `user_id` 有值
- **THEN** 目前 SHALL 與未提供時得到相同結果，不報錯

### Requirement: 號誌停等
A* 與路徑成本 SHALL 對途中每個有號誌的節點加上固定停等時間，模擬等待紅燈。

#### Scenario: 途中節點有號誌
- **WHEN** 路徑抵達 `has_signal = TRUE` 且不是終點的節點
- **THEN** SHALL 加 `SIGNAL_PENALTY_SECONDS / 3600` 小時（環境變數，預設 20 秒），每次抵達各計一次

#### Scenario: 起點與終點不計
- **WHEN** 起點或終點節點有號誌
- **THEN** SHALL NOT 為該節點加停等時間

#### Scenario: 不影響最佳性
- **WHEN** 加入號誌停等與 CCTV 加時
- **THEN** heuristic（直線距離除以動態速度上界）SHALL 仍不高估實際成本

#### Scenario: 不被替代路線倍率放大
- **WHEN** top-K 搜尋對已用路段乘上替代倍率
- **THEN** 倍率 SHALL 只乘在路段權重，號誌停等維持原值

### Requirement: Kafka route.request 接受 user_id
Kafka `route.request` payload SHALL 接受 optional `user_id`，未提供時視為 `None`。

#### Scenario: payload 不含 user_id
- **WHEN** `route.request` payload 不含 `user_id`
- **THEN** handler SHALL 以 `user_id=None` 規劃，不報錯

#### Scenario: payload 含 user_id
- **WHEN** payload 含 `user_id="abc"`
- **THEN** handler SHALL 把該值傳給 `plan_optimal_route(..., user_id="abc")`

### Requirement: 起訖點改接主要路網
原本的搜尋全部失敗時，系統 SHALL 檢查起訖點所在道路是否與主要路網相通，把不相通的一端改接到主要路網上最近的道路後再搜尋一次，並在結果說明。主要路網是規劃當下開放、且能依轉向規則互相到達的最大路段集合。

#### Scenario: 終點在柵門內或禁行區內
- **WHEN** 終點最近的道路無法從主要路網合法到達（例如機場管制區、徒步區時段）
- **THEN** SHALL 把終點改接到最大配對距離內、主要路網上最近的道路，並回傳路線
- **AND** `endpoint_adjustments` SHALL 含一筆 `{ endpoint: "destination", latitude, longitude, distance_m }`，座標為改接後的位置，距離從使用者指定的位置起算

#### Scenario: 起點開不出去
- **WHEN** 起點最近的道路無法合法到達主要路網
- **THEN** SHALL 以相同方式改接起點，`endpoint` 為 `"origin"`；終點本來就相通時 SHALL NOT 移動

#### Scenario: 附近有只能進不能出的道路
- **WHEN** 離終點最近的相通道路只能開進去、不能合法回到主要路網
- **THEN** 改接時 SHALL 略過該道路；但使用者直接指定該道路為終點時 SHALL 照常規劃、不改接

#### Scenario: 原本就有路線
- **WHEN** 原本的起訖點找得到合法路線，包括兩點在同一個封閉區內
- **THEN** 結果 SHALL 與未加入本功能時相同，`endpoint_adjustments` SHALL 為 `[]`

#### Scenario: 兩端都相通仍無解
- **WHEN** 起訖點所在道路都與主要路網相通，或路網沒有任何分量超過開放路段的一半
- **THEN** SHALL NOT 改接，維持回傳 `no path found between origin and destination`

#### Scenario: 附近沒有主要路網的道路
- **WHEN** 最大配對距離內沒有主要路網的道路
- **THEN** SHALL 回傳 `no path found between origin and destination`

#### Scenario: 開放時段改變
- **WHEN** 分時禁行的道路在不同時間規劃
- **THEN** 主要路網 SHALL 依該次規劃凍結的時間重新判斷，SHALL NOT 沿用其他時段的結果
