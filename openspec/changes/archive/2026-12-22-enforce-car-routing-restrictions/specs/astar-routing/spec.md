## MODIFIED Requirements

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

### Requirement: A* 路徑搜尋演算法
系統 SHALL 在遵守小客車規則的狀態空間中搜尋，使用 haversine 直線距離除以涵蓋動態速度的上界作為可採納 heuristic。

#### Scenario: 找到最短路徑
- **WHEN** 不同來向抵達同一節點而較便宜的來向不能轉入目標道路
- **THEN** A* SHALL 保留可以完成路徑的合法狀態，回傳搜尋範圍內最低成本合法路徑與總 cost（小時）

#### Scenario: 無可達路徑
- **WHEN** 考慮規則後無可達路徑
- **THEN** A* SHALL 回傳 None 或空路徑，不以額外時間換取違規

### Requirement: Penalty-based top-K 路徑
系統 SHALL 採用 penalty-based re-run 策略，在相同限制下回傳最多 K 條不同合法路線。

#### Scenario: 成功回傳多條路徑
- **WHEN** 要求備選、擴大 bbox 或生成無 CCTV 對照
- **THEN** SHALL 使用同一組可用道路、轉向限制及起訖；top-K 既用路段乘 3.0 搜尋替代，按不含替代倍率的真實成本升冪排序
- **AND** 行駛、途中號誌預設每節點 20 秒及既有方向性 CCTV 加時的明細 SHALL 與搜尋和 ETA 一致，不因對照而重複收費

#### Scenario: 可用路徑不足 K 條
- **WHEN** 只有不足 K 條不同合法路徑
- **THEN** SHALL 只回傳找到的合法路徑，不補空或放寬禁令
