# queue-aware-routing Specification

## Purpose

定義 multiagent-service 如何把 `queue.event` 對應到進入路口的路段，依三級車流加上通行時間、在離線或過期時撤銷，並在路線結果提供回堵依據與改道前後比較。

## Requirements
### Requirement: 消費 queue.event
multiagent-service SHALL 在 `TOPIC_HANDLERS` 註冊 `queue.event`、在 `_POOL_SIZES` 設為 1 條執行緒。`_record_deadline(msg)` SHALL 只對 `*.request` 計算請求期限；`queue.event` 在分派與 `_invoke()` 執行時的 `deadline` 均為 `None`，SHALL NOT 因 Kafka record timestamp 超過 `REQUEST_TTL_SECONDS − REPLY_MARGIN_SECONDS` 被丟棄。既有請求 TTL 與執行步驟逾時維持不變。

handler SHALL 依 `kafka-messaging` 的 `queue.event` 契約驗證 message key 與全部 13 個欄位（含型別、範圍、狀態和 `cycles` 六個子欄位間的一致性）。`name` 去除前後空白後不可為空；週期事件的 `snapshot_url` 必須恰為 `/cctv/cameras/{camera_id}/snapshot.jpg`，離線則必須為 `null`。通過後 SHALL 以 `_run_async()` 排到 FastAPI 主迴圈；執行更新時依 `observed_at` 比較時效與順序，不依 Kafka 入列或處理時間刷新效期。

#### Scenario: 有效事件
- **WHEN** 收到符合契約、未過期且比該攝影機已接受事件更新的 `queue.event`（含第一筆）
- **THEN** SHALL 更新該 `camera_id` 的狀態，並在同一次主迴圈執行中把受影響 approach edge 的新權重寫入 graph

#### Scenario: 欄位缺漏或格式錯誤
- **WHEN** 事件缺少任一必填欄位、任一欄位型別或值不符契約，或 `observed_at` 無法解析
- **THEN** SHALL 記 WARNING（含 `camera_id` 或 message key，以及出錯的欄位名）並略過，SHALL NOT 拋出例外，SHALL NOT 改變任何狀態或權重

#### Scenario: 不接受錯誤名稱或畫面路徑
- **WHEN** `name` 為空白、週期事件的 `snapshot_url` 為空值、絕對 URL 或指向另一支鏡頭，或 `offline` 仍有畫面 URL
- **THEN** SHALL 記 WARNING 並略過整筆事件，不得更新該鏡頭的最新時間

#### Scenario: 離線事件延遲但仍有效
- **WHEN** 預設 TTL 下收到 45 秒前發布的 `offline`，比同一攝影機目前的 `congested` 更新
- **THEN** SHALL 通過分派及執行緒池兩處請求期限檢查，立即撤銷該攝影機的加成，不等下一輪過期檢查
- **AND** 同樣延遲 45 秒的 `route.request`、`chat.request` 或 `geocode.request` 仍 SHALL 被請求 TTL 擋下

#### Scenario: 重複或亂序事件
- **WHEN** 事件的 `observed_at` 早於或等於同一 `camera_id` 已接受的最新時間（含先收到 `offline`，再收到舊 `congested`）
- **THEN** SHALL 略過該事件，SHALL NOT 改變狀態、權重或刷新效期；即使轉為 `offline` 或 `stale` 也 SHALL 保留最後接受時間

#### Scenario: 一收到就已過期的事件
- **WHEN** 在主迴圈套用時，事件的 `observed_at` 距今超過 `QUEUE_STALE_S`（預設 300 秒）
- **THEN** SHALL 略過該事件，SHALL NOT 產生加成；恰好 300 秒在預設值下仍有效

#### Scenario: 未訂閱時行為不變
- **WHEN** `KAFKA_SUBSCRIBE_TOPICS` 不含 `queue.event`
- **THEN** 路線規劃結果 SHALL 只依 VD 基礎權重與號誌停等計算，回堵欄位 SHALL 為預設值（`queue_delay_min = 0`、`queue_cameras = []`、`queue_baseline = null`）

### Requirement: 攝影機對應 approach edge
第一次收到某 `camera_id` 的有效事件時，系統 SHALL 以事件的路口座標，在 60 m 內找最近且 `has_signal = True` 的 node；找不到時改取 60 m 內最近的 node。接著選出所有 `target_node_id` 為該 node、且進入路口前最後一段道路幾何（沒有幾何時用 `source → target` 兩端點）的方位角與 `approach_bearing_deg` 相差 ≤ 35° 的 edge，作為該攝影機的 approach edge，並快取結果。之後的有效事件若帶不同的路口座標或 `approach_bearing_deg`，SHALL 移除該攝影機在舊 edge 的加成並重新對應，不需重啟服務；同一 edge 上其他攝影機的加成不受影響。

#### Scenario: 對應成功
- **WHEN** 路口 node 有一條進入 edge 的方位角為 92°，事件的 `approach_bearing_deg` 為 90°
- **THEN** 該 edge SHALL 成為此攝影機的 approach edge

#### Scenario: 方位角跨越 0°
- **WHEN** 進入 edge 的方位角為 355°，`approach_bearing_deg` 為 10°
- **THEN** 兩者相差 15°，該 edge SHALL 被選為 approach edge

#### Scenario: 方位角不符
- **WHEN** 進入 edge 的方位角為 270°，`approach_bearing_deg` 為 90°
- **THEN** 該 edge SHALL NOT 被選為 approach edge

#### Scenario: 彎曲的進入路段
- **WHEN** 進入 edge 的起點到終點連線為 90°，但停止線前最後一段道路為 0°
- **THEN** SHALL 以 0° 比對，`approach_bearing_deg` 為 90° 的攝影機 SHALL NOT 對應到該 edge

#### Scenario: 校正座標或方向
- **WHEN** 攝影機 A 已對應 edge 11 並加 120 秒，同一 edge 另有攝影機 B 的 90 秒；A 的下一筆有效事件把方位角由 90° 改為 270°，符合 edge 12
- **THEN** edge 11 SHALL 立即改加 B 的 90 秒，A 只出現在 edge 12；A 的加成 SHALL 依該事件重新計算

#### Scenario: 對應不到任何 edge
- **WHEN** 60 m 內沒有 node，或沒有方位角相符的進入 edge
- **THEN** SHALL 記 WARNING，該攝影機 SHALL NOT 產生加成，也 SHALL NOT 出現在任何路線的 `queue_cameras`

#### Scenario: 啟用前核對進入方向
- **WHEN** 為候選路口執行對應檢查
- **THEN** SHALL 列出路口 node、候選 edge ID、道路名、方位角及端點座標供目視核對；若對應至路口內部短連接線而非目標進入路段，SHALL 修正座標／方向並重查，或另選路口

### Requirement: 回堵通行時間加成
`main.py` SHALL 以 `QueueAwareWeightProvider`（`src/agents/queue_overlay.py`）包住 `TaipeiWeightProvider`，並把它交給 `run_periodic_vd_refresh()` 與 `kafka_runtime.set_weight_provider()`。攝影機的 `traffic_level` SHALL 與事件 `state` 分開，依最近一輪轉綠原車列及連續未消散次數決定。≥ 8 輛或連續至少兩輪未消散優先為 `heavy`（係數 1）；否則 0–1 輛、剩餘 0 且已消散才為 `light`（係數 0）；其餘為 `moderate`（係數 0.25）。`offline`、`stale` 等級為 `null`、不加時。其 approach edge 的權重 SHALL 為「基礎權重 + 加成」，加成為 `係數 × (cycle_length_s 或 QUEUE_DEFAULT_CYCLE_S) × QUEUE_PENALTY_CYCLES / 3600` 小時（預設 `QUEUE_DEFAULT_CYCLE_S = 120`、`QUEUE_PENALTY_CYCLES = 1.0`）；同一 edge 對應多支加時攝影機時只取最大一份，不累加；同值由 `camera_id` 字典序最小者提供。任何事件或逾時導致狀態改變時 SHALL 重算該 edge 的最大值；沒有生效者才回到基礎權重。基礎權重指內部 provider `apply_to_graph()` 寫入的權重：攝影機第一次對應到某條 edge 時，以當下的 `graph.get_weight()` 記錄；之後只在 `apply_to_graph()` 中、內部 provider 寫完之後更新。

#### Scenario: 進入 congested
- **WHEN** 某攝影機事件 `state = "congested"`、`cycle_length_s = 100`，其 approach edge 基礎權重為 0.01 小時
- **THEN** 處理完該事件後、不等 VD 重算，該 edge 權重 SHALL 變為 `0.01 + 100 / 3600` 小時

#### Scenario: 第一次對應就是 congested
- **WHEN** 某攝影機的第一筆事件就是 `congested`，其 approach edge 目前權重為 0.02 小時
- **THEN** 0.02 SHALL 被記為基礎權重，edge 權重 SHALL 變為 `0.02 + 加成`

#### Scenario: 防禦性處理缺少實測值
- **WHEN** 收到其餘欄位均有效但 `cycle_length_s` 明確為 `null` 的 `congested` 事件（正常發布者必有兩個連續週期，不會產生此值）
- **THEN** 消費端 SHALL 防禦性地以 `QUEUE_DEFAULT_CYCLE_S` 計算加成；若欄位不存在、為零或負數，仍 SHALL 依契約拒絕整筆

#### Scenario: 首輪沒有實測週期
- **WHEN** 使用預設設定，攝影機首次未消散，原車列 1–7 輛、`cycle_length_s=null`
- **THEN** SHALL 為 `moderate`，立即加 30 秒；即使分類器回報首次未消散且剩餘數剛好為零，仍適用

#### Scenario: 首輪達繁重門檻
- **WHEN** 使用預設設定，首次未消散、原車列 ≥ 8 輛且 `cycle_length_s=null`
- **THEN** SHALL 為 `heavy`、加 120 秒，而非 30 秒

#### Scenario: 已消散仍按轉綠原車列分級
- **WHEN** 某路段僅有一支攝影機，週期為 120 秒，本輪狀態 `clear` 且剩餘 0
- **THEN** 原車列為 0–1、2–7、≥ 8 輛時 SHALL 分別套用 0、30、120 秒，取代舊加成而非累加

#### Scenario: 分類消散但未清空
- **WHEN** 使用預設倍率，週期為 120 秒，原車列僅 1 輛且仍未通過，分類器卻判為已消散
- **THEN** SHALL 為 `moderate`，加 30 秒

#### Scenario: 連續未消散優先於車數
- **WHEN** 原車列僅一輛但連續第二輪未消散，實測週期 88 秒
- **THEN** SHALL 為 `heavy`、加 88 秒，不再另加首次的 ¼ 週期

#### Scenario: 共用路段的最大加成退場
- **WHEN** 同一條 edge 上 A 與 B 分別有 120 與 90 秒的有效加成
- **THEN** 該 edge SHALL 只加 120 秒；A 降為稀少、中斷或過期後，SHALL 立即改加 B 的 90 秒，B 也失效後才回到基礎權重

### Requirement: 加成不被 VD 重算覆蓋也不累加
VD 重算呼叫 `QueueAwareWeightProvider.apply_to_graph()` 時，系統 SHALL 先讓內部 provider 寫入新的基礎權重、更新 approach edge 的基礎權重紀錄，再對生效中的加成重新疊加。系統 SHALL NOT 把已含加成的權重記為基礎權重。

#### Scenario: congested 期間 VD 重算
- **WHEN** 某 edge 加成中，VD 重算後其基礎權重由 0.01 變為 0.012 小時
- **THEN** 該 edge 權重 SHALL 為 `0.012 + 加成`

#### Scenario: 重複收到 congested 事件
- **WHEN** 同一攝影機連續收到三筆 `congested` 事件、`cycle_length_s` 相同
- **THEN** approach edge 權重 SHALL 維持「基礎權重 + 一份加成」，SHALL NOT 累加成三份

### Requirement: 過期與斷線時退回 VD 車速
系統 SHALL 在 lifespan 啟動 `run_periodic_queue_expiry()`，每 30 秒呼叫 `expire_stale()`。最近狀態為 `clear`、`queued` 或 `congested` 且 `observed_at` 距今超過 `QUEUE_STALE_S`（預設 300 秒）時，下次檢查 SHALL 轉為 `stale`、清空 `cycles`、`snapshot_url` 與連續數。有效 `offline` 立即生效、不等檢查，也不再改為 `stale`。兩種情況均 SHALL 立即撤銷該攝影機的加成並重算共用路段。shutdown 時 SHALL 取消並等待背景工作結束。

#### Scenario: 事件過期
- **WHEN** 路段唯一加成中的攝影機已超過 `QUEUE_STALE_S` 秒沒有新事件
- **THEN** 下一次檢查後 approach edge 權重 SHALL 回到基礎權重，該攝影機在路線結果中的 `state` SHALL 為 `stale`

#### Scenario: 收到 offline
- **WHEN** 唯一加成中的攝影機收到仍有效且較新的 `state = "offline"` 事件（任何合法 `reason`）
- **THEN** approach edge 權重 SHALL 立即回到基礎權重，後續檢查 SHALL 維持 `offline` 直到收到更新的有效事件

#### Scenario: 服務啟停與同一份權重狀態
- **WHEN** `main.py` 執行 lifespan
- **THEN** 初次 `rebuild()`、`apply_to_graph()`、Kafka runtime、VD 刷新及過期工作 SHALL 共用同一個 overlay 和 graph；關閉時 SHALL 取消並等待過期工作，不留下存活任務

### Requirement: 路線結果附帶回堵資訊
`plan_optimal_route()` 的每條路線 SHALL 附上以下欄位，且 SHALL 一律輸出（沒有回堵資訊時為預設值）：
- `time_breakdown`：`driving_seconds`（行駛）、`signal_count`（途中號誌數）、`signal_seconds`（號誌停等）、`queue_seconds`（CCTV 加時）。三項秒數由本次搜尋的原始成本分解，精確至毫秒；`estimated_time_min` 由未四捨五入的總時間換算。
- `queue_delay_min`：該路線每次抵達加成中的進口各計一次，同次有多支攝影機時只取最大值（先累加原始值，再換算分鐘、四捨五入至小數點後 2 位），沒有時為 0。因禁轉而重複經過同一進口時，每次都計入，與 A* 及 `route_cost_hours()` 的成本一致。`estimated_time_min` SHALL 已包含這段延遲。
- `queue_cameras`：approach edge 出現在該路線上的攝影機，依路線順序、同一 edge 再按 `camera_id` 排列，每筆包含 `camera_id`、`name`、`latitude`、`longitude`、`state`（`clear` / `queued` / `congested` / `offline` / `stale`）、`traffic_level`（`light` / `moderate` / `heavy` / `null`）、`consecutive_uncleared`、`approach_edge_id`（該路線對應的進入路段 ID）、`penalty_seconds`（該路段勝者實際貢獻的秒數，重複經過時為各次合計，保留至毫秒，其他鏡頭為 0）、`penalty_min`（同一加成換算分鐘，取小數 2 位）、`cycles`（0–2 筆，欄位同 `queue.event`）、`snapshot_url`（可為 `null`）、`observed_at`、`approach_coordinates`（該路線實際經過的那條 approach edge 的形狀，`[lat, lng]` 陣列；有 edge 幾何時用幾何，否則用兩端點）。
- `offline` 與 `stale` 的 `queue_cameras` 項目 SHALL 保留最後的 `observed_at`，但 `penalty_seconds`、`penalty_min` 與 `consecutive_uncleared` 為 0、`cycles=[]`、`snapshot_url=null`。

#### Scenario: 途中號誌與 CCTV 分列
- **WHEN** 預設每節點 20 秒，起點、終點及途中 8 個節點有號誌，行駛 197.3 秒，CCTV 加時 30 秒
- **THEN** SHALL 只計 8 個途中節點、停等 160 秒，與行駛及 CCTV 合計 387.3 秒，A*、排序與 ETA 使用同一成本；未訂閱時仍 SHALL 顯示 160 秒號誌且 CCTV 為 0

#### Scenario: 路線經過回堵路段
- **WHEN** 第 2 條路線經過一條加成 2 分鐘的 approach edge
- **THEN** 該路線的 `queue_delay_min` SHALL 為 2.0，`queue_cameras` SHALL 包含該攝影機且 `penalty_min` 為 2.0

#### Scenario: 路線經過正常路口
- **WHEN** 路線經過等級為 `light` 的攝影機 approach edge
- **THEN** `queue_cameras` SHALL 包含該攝影機、`penalty_min` 為 0，`queue_delay_min` SHALL 不因它增加

#### Scenario: 共用進入路段的延遲只計一次
- **WHEN** 路線僅經過一條有加成的 edge，同一 edge 有攝影機 A、B，候選加成分別為 2 和 1.5 分鐘，或同為 2 分鐘
- **THEN** `queue_delay_min` SHALL 為 2，`queue_cameras` 仍列出兩者，A 的 `penalty_min` 為 2、B 為 0；ETA 只增加 2 分鐘

### Requirement: 改道前後比較
`plan_optimal_route()` SHALL 在第一次 `find_top_k_routes()` 前取得不可變 `snapshot()`（無此方法時視為空快照）。快照 SHALL 含所有已對應 edge 的 ID、基礎權重、實際加成（含 0）、所有關聯 `camera_ids`、勝者 ID（可空），以及每支已對應攝影機的 ID、名稱、座標、狀態、連續數、`cycles` 深拷貝、`snapshot_url` 與 `observed_at`。`clear`、`queued`、`offline`、`stale` 也必須保留，不能只複製加成中的 edge。

規劃 SHALL 在第一個 await 之前同步完成候選路線、原路線與未四捨五入的成本比較。快照有加成時，使用 `astar()`、`weight_overrides`（把加成 edge 設回基礎權重）及最終 `raw_routes` 相同的起訖 node 與 bbox 算原路線，不改寫 graph。車程與 `estimated_time_min` 都用 `route_cost_hours()`（含路徑內部號誌停等）。之後僅依快照、已計算的成本和靜態幾何產生回堵欄位。

原路線經過加成路段時，頂層 `queue_baseline` SHALL 包含 `edges`、`coordinates`、`polyline`、`estimated_time_min`（原路線含回堵）、`estimated_time_min_without_queue`（扣除每條 edge 的實際加成）、`rerouted`（含回堵的原路線比 `routes[0]` 慢 **超過** 1 秒）與 `queue_cameras`（原路線上 `moderate` 或 `heavy` 的攝影機，欄位與各路線相同，含原路線的 `approach_coordinates`）。

#### Scenario: 回堵造成改道
- **WHEN** 原路線經過 `moderate` 或 `heavy` 路段，加成後另一條路比原路線快超過 1 秒
- **THEN** `queue_baseline.rerouted` SHALL 為 `true`，`queue_baseline.estimated_time_min` SHALL 大於 `estimated_time_min_without_queue`
- **AND** 即使建議路線完全不經過該鏡頭，`queue_baseline.queue_cameras` 仍 SHALL 含該鏡頭；建議路線的延遲及攝影機清單 SHALL NOT 因此增加

#### Scenario: 差距正好一秒
- **WHEN** 未四捨五入的原路線含回堵車程只比建議路線慢 1 秒，即使兩條路徑不同
- **THEN** `queue_baseline.rerouted` SHALL 為 `false`

#### Scenario: 回堵但原路線仍最快
- **WHEN** 原路線經過 `congested` 路段，但加成後仍是第一條建議路線
- **THEN** `queue_baseline.rerouted` SHALL 為 `false`，`queue_baseline.estimated_time_min` SHALL 等於 `routes[0].estimated_time_min`

#### Scenario: 沒有影響原路線的回堵
- **WHEN** 快照中沒有加成，或原路線不經過任何加成中的 edge
- **THEN** `queue_baseline` SHALL 為 `null`

#### Scenario: 規劃途中收到事件
- **WHEN** `plan_optimal_route()` 正在等待資料庫查詢時，主迴圈處理了一筆讓原本 `queued` 的攝影機進入 `congested` 的事件或執行了 VD 重算
- **THEN** 這次回應的 `estimated_time_min`、`time_breakdown`、`queue_delay_min`、`queue_cameras` 與 `queue_baseline` SHALL 仍全部依規劃開始時的快照，彼此一致

#### Scenario: 不修改 graph
- **WHEN** 有加成時呼叫 `plan_optimal_route()`，期間沒有其他事件、VD 重算或過期工作改寫 graph
- **THEN** 呼叫前後所有 edge 的權重 SHALL 相同

