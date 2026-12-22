## MODIFIED Requirements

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

## ADDED Requirements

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
