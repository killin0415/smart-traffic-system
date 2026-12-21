## Context

目前資料流：`run_periodic_vd_refresh()`（`backend/multiagent-service/src/agents/vd_traffic.py`）定期抓 TDX VD → `TaipeiWeightProvider.rebuild()` → `apply_to_graph()` 以 `graph.update_weight(edge_id, length_km / speed)` 覆寫所有 edge 權重，再呼叫 `graph.recompute_speed_bound()`（`src/agents/weight_provider.py`）。`astar()` 對有號誌的 node（終點除外）另加 `SIGNAL_PENALTY_HR`（`src/agents/routing.py`）；`find_top_k_routes()` 以 `weight_overrides` 做 penalty-based top-K，最後用 `route_cost_hours()`（edge 權重加總，加上路徑內部每個號誌 node 的 `SIGNAL_PENALTY_HR`，與 A* 搜尋的成本模型相同）重新計算車程並排序。`plan_optimal_route()` 在 `find_top_k_routes()` 之後還有三個 await（測速照相查詢、`_parking_for_destination()`、`load_edge_geometries()`）。

`handle_route_request()`（`src/kafka/consumer.py`）用 `asyncio.run_coroutine_threadsafe(_run(), loop)` 在 FastAPI 主迴圈執行路線請求，並非經 `_run_async()`；MCP 的 `plan_route()`（`src/mcp_servers/routing_tool.py`）則直接 `await plan_optimal_route(...)`。兩者都傳入 `kafka_runtime.get_weight_provider()`。目前 Kafka consumer 依 topic 分執行緒池（`_POOL_SIZES`），在分派前以 record timestamp 丟棄超過 `REQUEST_TTL_SECONDS − REPLY_MARGIN_SECONDS` 的訊息；D8 將把這項檢查限定在請求訊息。

限制：
- 臺北市 CCTV 由 TDX 提供清單，每支附 `https://hls.bote.gov.taipei/live/index.html?id=NNN` 播放頁。播放頁每次載入限看 150 秒，伺服器有 HTTP 429 限流；長期連續介接須另向交通管制工程處申請。
- 例如號誌週期 120 秒、綠燈 30 秒時，兩次完整綠燈已需 150 秒，再加追蹤器暖機就放不進單段影片。
- 一人開發、期末專題四週。重點是在 Demo 中穩定重現「稀少不加時、普通或繁重可能改道、斷線撤回該鏡頭加時」，以及資料集上可量化的 MAE／F1。
- multiagent-service 的 Docker image 目前沒有 PyTorch；YOLO 會帶入大型相依套件。

## Goals / Non-Goals

**Goals:**
- 以單一路口、單一行車方向，判讀每個號誌週期的原車列是否消散。
- 按最近一輪轉綠原車列及未消散狀態推算三級車流成本；收到有效的中斷事件或檢查出過期時，立即撤銷該攝影機的加成。
- 路線結果帶出回堵依據（辨識畫面、兩個週期的車數、改道前後車程），供前端呈現。
- 提供可重現的資料集切分、訓練與評估流程，能產出 MAE 與 F1 報告。實際資料與報告移至 `validate-cctv-field-footage`。

**Non-Goals:**
- 不做多路口、多方向或全市 CCTV 監測。
- 不做長期連續串流擷取，也不規避播放頁的 150 秒上限。
- 不預測號誌時制、不串接號誌控制系統。
- 不把回堵狀態寫入資料庫或保留歷史（狀態只在記憶體中）。
- Chat 回覆不額外描述回堵（`_summarise_route_result()` 的白名單 `_ROUTE_SUMMARY_KEYS` 不變，不額外把週期或座標送入 DeepSeek）；`route_payload` 仍帶完整結果給前端。
- 不微調 YOLO 權重；先用 COCO 預訓練模型，辨識不足時再另開 change。

## Decisions

### D1. 影像分析放在獨立的 `backend/cctv-service/`，以 Kafka `queue.event` 傳結果

- **選擇**：新服務（FastAPI、`uv`、預設 port 8010），每個攝影機一條背景工作執行緒；每判讀完一個週期、或影像來源結束時，發布 `queue.event`（key 為 `camera_id`）。
- **理由**：YOLO / PyTorch 相依套件很大，放進 multiagent-service 會拖慢它的建置與啟動；影像處理是 CPU 密集的阻塞工作，不適合與 A* 共用同一個 asyncio loop。以事件串接也符合現有 Kafka 微服務架構與 `kafka-messaging` 的 event pattern。
- **替代方案**：(a) 放進 multiagent-service 背景工作：部署最少，但相依套件與 CPU 互相干擾；(b) 重新啟用 `traffic.metrics`：`service-structure` 已明定不預設訂閱，而且語意是舊的擁塞係數，改用新 topic 較清楚。新 topic 依 `<domain>.<verb>` 命名為 `queue.event`。

### D2. 號誌相位來源：重播只用標註，即時擷取只用號誌燈 ROI

- `AnnotationPhaseSource` 只讀人工標註的綠燈起訖。每段重播片段必須在 `labels.csv` 有有效週期，或經人工檢視後在同名 `.json` sidecar 標明 `no_valid_cycle: true`。後者只送影格、不產生相位或樣本；清單至少要有一個有效週期。缺標、標記與標註衝突或整份清單無有效週期時，API 回 409；啟動自動重播時則記 WARNING 並保持 idle。
- `SignalRoiPhaseSource` 只用 `signal_roi`（缺少時即時擷取 API 回 409）。以 HSV 綠色像素比例判斷，持續 1 秒才確認狀態。第一個穩定狀態只用於初始化；必須先見到穩定非綠，再有穩定綠燈才算開始，避免半途接入把綠燈尾段當成一整輪。保留這 1 秒內的追蹤結果，切換時間與車列取自穩定區段的第一幀，不是確認當下。
- 兩種來源不互相退回。先驗證片段、sidecar 與相位，再按 D12 切換來源。
- **理由**：評估要分開衡量「車輛計數與判讀」和「相位偵測」，標註相位讓 MAE／F1 只反映前者；Demo 用重播也就與評估用的是同一套相位。即時擷取沒有標註，只能靠畫面中的號誌燈。
- **替代方案**：以車流動態推估相位（排隊車開始移動視為綠燈）：不需要看到號誌燈，但與要量測的車流本身耦合，誤差會互相放大。

### D3. 原車列與剩餘車數的定義

- 每台車以 bounding box 底邊中點作為參考點。停止線以兩點定義，並以 `upstream_side_point` 判斷上游側。
- **原車列**：綠燈開始那一幀中，已確認（confirmed）、參考點在車道多邊形內且位於上游側的追蹤 ID。綠燈期間才進入畫面的 ID 不計入。
- **通過**：參考點由上游側變到下游側。
- **剩餘車數**：綠燈結束時，原車列中尚未通過的 ID 數。追蹤中斷（lost）的 ID 以最後位置判斷：仍在上游側就算剩餘。
- **特徵**：`remaining_ratio = remaining / queued`（`queued = 0` 時為 0），以及 `crossed_during_green`。這是計畫書所列的兩個特徵。
- **暖機**：每次開啟片段（含循環換段）或開始即時擷取都重建追蹤器與相位狀態。從首幀起先處理 `WARMUP_S = 1` 秒的影格（預設 5 fps、`n_init=2`）；不足 1 秒就開始的綠燈整輪略過，不當成排隊 0 輛。恰好第 1 秒開始可以採計。
- 綠燈起訖必須在同一段內完整可見，不跨段拼接車輛 ID。暖機內開始、開頭已綠或結束未確認的週期不判讀、不發事件，也不作為訓練或評估樣本。只在下一個可判讀週期結束時按 D4 檢查間隔。
- **替代方案**：以「速度低於門檻」界定排隊車，可排除綠燈前還在行進的車，但需要穩定的像素到公尺換算。這裡改用車道多邊形只框停等區來達到同樣效果。

### D4. 決策樹判讀 + 連續週期狀態機（以影片時間判斷連續性）

- `DecisionTreeClassifier(max_depth=3, class_weight="balanced", random_state=0)`，輸入 D3 的兩個特徵，輸出 `uncleared`（未消散）。標籤是人工判斷的回堵狀態。`queued = 0` 的週期直接視為消散，不進模型。
- **兩種時間**：`wall_time` 為處理時的 UTC 時間，用於 `observed_at` 及 `cycles[]`；`media_time` 為影片時間，即時擷取等於 `wall_time`，重播取 sidecar 的 `started_at` 加上影格相對時間戳。不能用按下重播的時間推算號誌間隔。
- **校準**：`C` 是 `cameras.json` 的 `cycle_length_s`，重播時可用片段 sidecar 的同名正數覆寫。第一週分別量測尖峰和離峰的相鄰綠燈起點間隔 `P`，須滿足 **`0.75C < P ≤ 1.5C`**。此時任何一個週期不超過 `1.5C`，漏一輪至少跨兩個週期，合計嚴格大於 `1.5C`。下界不能包含等號：`C=120`、`P=90` 時漏一輪剛好 180 秒。`P=80` 時漏一輪的 160 秒也無法只靠時間與一次長週期區分。超界時須重新校準、分時段填入覆寫值（例如 `C=80`），或更換路口；即時擷取只用已校準的攝影機設定。這是適用前提，不保證能識別未校準的變時制。
- **連續性**：比較前後兩次已判讀綠燈起點的 `media_time` 差 `Δ`。同一來源、同一輪播放、有效 `C` 未改變，且 `0.75C < Δ ≤ 1.5C`（`CONSECUTIVE_GAP_RATIO = 1.5`）才連續，此時事件 `cycle_length_s = Δ`。首輪無前值、時間倒退／重複、間隔超界、變更 `C` 或清單循環時，先清空 `t_prev`、計數與 `cycles`，本次事件 `cycle_length_s = null`。循環由來源明確通知，不只靠時間倒退判斷；換段時不虛構 `offline` 或週期事件。
- **每次判讀**：未消散則累加，1 為 `queued`、≥ 2 為 `congested`；消散則歸零為 `clear`，清空先前的車列紀錄。`clear`、`queued` 只帶本週期，`congested` 帶最近兩個連續未消散週期；皆更新 `t_prev`。來源結束由 worker 發布 `offline`，計數歸零、`cycles=[]`、`cycle_length_s=null`、`snapshot_url=null`，清除前一來源的 `t_prev` 和畫面，但保留發布端最後時間戳以確保事件有序。
- **150 秒內的素材選擇（方案 C）**：
  - A（優先）：選短週期路口。例如 `P=90`、綠燈 30 秒，第一個綠燈在第 1 至 30 秒開始才可完整觀測兩輪。若起錄相位均勻，機率約 `29/90 ≈ 32%`，不能保證單段就夠。
  - B（補足）：人工選取同一攝影機、時間相接且不重疊的片段，依拍攝順序重播。Demo 至少備妥 **3 個連續未消散週期**，讓第二輪起的連續回堵判讀有時間展示（首輪仍依 D5 分級）。例：兩段分別涵蓋第 0–150 秒與第 155–305 秒，綠燈於第 8、98、188 秒開始、各 30 秒；間隔皆 90 秒，第三次起點為第二段第 33 秒。僅用實際拍到的完整週期，不補幀、不拼接跨段綠燈。
- **為何用決策樹而不是門檻**：追蹤 ID 切換與遮擋會讓剩餘車數偏離真值，人工「是否消散」的判斷也不是單純 `remaining == 0`（例如只剩一台機車）。淺層決策樹能從開發集學出門檻組合，而且規則可以直接畫在報告裡說明。

### D5. 回堵加成以包裝器疊加在 VD 權重之後

- **選擇**：`backend/multiagent-service/src/agents/queue_overlay.py` 新增 `QueueAwareWeightProvider(inner, graph)`，實作現有 `WeightProvider` Protocol 並包住 `TaipeiWeightProvider`：
  - `rebuild()`、`get_speed()` 直接轉呼叫內部 provider。
  - 內部狀態：每支攝影機的最新事件與對應的 approach edge、每條 approach edge 的「基礎權重」`_base[edge_id]`。
  - **車流與消散分開**：`queue.event` 的 13 欄與 D4 狀態機不變。只看 `cycles[-1]` 的轉綠原車列，不算後續到車。≥ 8 輛或連續至少 2 輪未消散為 `heavy`（1 週期）；其餘 0–1 輛且剩餘為零、判讀已消散才是 `light`（0）；其餘為 `moderate`（¼ 週期），包括 2–7 輛已消散、首次未消散或仍有殘車。`offline` / `stale` 無等級、無加時。`clear` 不等於 `light`。
  - 候選加成為 `等級係數 × (cycle_length_s 或 QUEUE_DEFAULT_CYCLE_S) × QUEUE_PENALTY_CYCLES / 3600` 小時（預設 1.0 倍）。第一輪或缺實測值 `null` 時使用預設 120 秒，不接受缺欄、零或負值。每條 edge 只取未四捨五入的最大值，同值取 `camera_id` 字典序最小者。只有勝者的 `penalty_seconds`、`penalty_min` 記實際加成（由原始值分別取小數 3 位和 2 位），其他攝影機為 0。任一來源退出時重算最大值，沒有其他貢獻者才退回基礎權重。
- **權重寫入時機**（兩條路徑都直接寫進 graph）：
  1. **收到事件時**：`handle_event()` 更新攝影機狀態後，立刻對受影響的 edge 寫入 `_base + 加成`（或 `_base`）。`expire_stale()` 移除加成時也一樣立即寫回。
  2. **VD 重算時**：`apply_to_graph(graph)` 先呼叫內部 provider 的 `apply_to_graph()`（寫入新的基礎權重並重算速度上界），再以 `graph.get_weight()` 更新所有 `_base`，最後對有加成的 edge 寫入 `_base + 加成`。
- **基礎權重的取得**：攝影機第一次對應到某條 edge 時，若該 edge 還不在 `_base`，以當下的 `graph.get_weight()` 記為基礎權重；此時 overlay 從未寫過這條 edge，讀到的一定是內部 provider 寫的值。之後只在 `apply_to_graph()` 內、內部 provider 寫完之後更新 `_base`。overlay 從不把含加成的權重記為基礎權重。
- 加成只會讓權重變大，A* 的 haversine 啟發式（`heuristic_speed_kmh()` 取速度上界）仍然 admissible，不需要另外重算上界。
- `main.py` 改為建立包裝器，並把它同時交給 `run_periodic_vd_refresh()` 與 `kafka_runtime.set_weight_provider()`。這樣 VD 每次重算都會重新疊加，route handler 與 MCP tool 也都拿得到加成資訊。
- **理由**：VD 重算會覆寫全部權重；疊加在 `apply_to_graph()` 之後才不會被洗掉，也不會因重複套用而累加。與 `tune-eta-signal-density` 打算在 `apply_to_graph()` 內乘路口密度係數的做法相容，因為係數會在基礎權重裡。
- **跨 change 的文字差異**：`taipei-opendata-rebuild` 與 `tune-eta-signal-density` 的 spec 把 edge 權重寫成 `length_km / speed`（或再乘係數）。本 change 之後，這些公式描述的是「基礎權重」；回堵中的 approach edge 在 graph 上的權重是基礎權重加上加成。歸檔時核對 `astar-routing` 的「動態 weight 更新」（兩個 change 都修改）與 `weight-provider` 的「套用 weight 到 in-memory graph」（由 `taipei-opendata-rebuild` 新增）。三者最後歸檔時須確認兩處均區分基礎與實際權重，並保留已生效的路口密度係數。
- **替代方案**：(a) 在 `astar()` 加 per-request 的額外成本函式：不改 graph，但 `route_cost_hours()` 以 `graph.get_weight()` 計算的車程會漏掉加成，結果中的 ETA 不一致；(b) 改 `TaipeiWeightProvider.get_speed()` 降速：會跟 Tier 1/2/3 邏輯糾纏，也和尚未 archive 的 `weight-provider` spec 重疊。

### D6. 攝影機到 approach edge 的對應

- 第一次收到某 `camera_id` 的事件時才對應，並快取結果：以事件中的路口座標找 60 m（模組常數 `QUEUE_SNAP_RADIUS_M`）內最近、`has_signal=True` 的 node；找不到就取 60 m 內最近的 node。再選出 `target_node_id` 為該 node、且最後一段道路幾何的方位角與 `approach_bearing_deg` 相差 ≤ 35° 的 edge；彎路的起訖連線可能指向別的方向，沒有幾何時才用兩端點。
- 快取以座標與方位角為準。校正 `cameras.json` 只會重啟 cctv-service，所以後續事件的座標或方位角改變時，先移除該鏡頭在舊 edge 的貢獻再重新對應，不要求重啟 multiagent-service。
- 一支攝影機可能對應到多條 approach edge（例如主線與匝道同方向匯入）。但一條路線是簡單路徑，經過路口 node 時只會從其中一條 edge 進入，所以在**單一路線**的 `queue_cameras` 中，`approach_coordinates` 只描述該路線實際經過的那條 edge。
- 對應不到任何 edge 時記 WARNING；攝影機狀態仍保留，只是不會加成，也不會出現在任何路線上。
- 第一週用 `backend/multiagent-service/scripts/check_cctv_approach.py` 共用正式對應函式，列印候選 node、edge ID、道路名、方位角及端點座標，疊到路網上核對進入停止線前的方向。若選到分隔島間或路口內的短連接線，調整路口座標／方位角再驗證，必要時換路口；不把臨時 edge ID 寫入設定。
- **理由**：OSM 路網重建後 edge ID 會變，設定檔寫死 edge ID 很容易失效；TDX CCTV 的 `LinkID` 屬於 TDX 路段編碼，也無法直接對應 OSM edge。座標加方位角在每次重建後都能重新算出。

### D7. 改道前後比較：固定快照，以同一成本模型比較

- **快照**：`plan_optimal_route()` 在第一次 `find_top_k_routes()` 前呼叫 `snapshot()`（無此方法視為空快照）。快照包括每條已對應 edge 的 ID、基礎權重、實際加成（含 0）、全部 `camera_ids` 及勝者 ID（可空），以及對應攝影機的不可變副本（含未加成者）：ID、名稱、座標、狀態、連續數、`cycles`、`snapshot_url`、`observed_at`。巢狀陣列也不能引用可變狀態。
- 快照、最終 bbox 的搜尋與原路線計算都在 `plan_optimal_route()` 第一個 await 前同步完成。其後只用快照、已算好的成本、靜態拓撲及 DB 附加資料（測速、停車、幾何），不再讀可變權重或即時攝影機狀態。`queue_delay_min` 對每次抵達的進口加總後才轉分鐘、取小數 2 位；不累加攝影機的顯示值。禁轉規則（`enforce-car-routing-restrictions`）可能讓合法路線重複經過同一進口，此時每次各收一次，與搜尋成本一致。
- **原路線**：快照中有加成時，以 `astar(graph, start_id, end_id, weight_overrides={加成 edge: 基礎權重}, search_box=bbox)` 算出「不考慮回堵」的原路線，`bbox` 與產生最終 `raw_routes` 的那次相同，不修改 graph。
- **車程**：一律用 `route_cost_hours()`（edge 權重加總 + 路徑內部號誌停等），與 A* 搜尋、`find_top_k_routes()` 排序、`estimated_time_min` 是同一個成本模型。維持 `SIGNAL_PENALTY_SECONDS` 預設 20 秒，只計路徑內部 `has_signal` 節點，不依間距合併，不套用其他 change 的密度係數。原路線在回堵下的車程 = `route_cost_hours(原路線)`；不含回堵的車程 = 上式減去原路線經過的加成總和。
- **時間明細**：候選路線成本固定後、第一次等待 DB 之前拆出 `time_breakdown`：`signal_count`、`signal_seconds`、`queue_seconds` 及 `driving_seconds`（未四捨五入總秒數扣除號誌與該路線快照加時）。API 的秒數保留至毫秒，`estimated_time_min`、`queue_delay_min` 仍由原始值獨立取小數 2 位。
- **`rerouted`**：以未四捨五入的成本比較，`原路線在回堵下的車程 − routes[0] 的車程 > 1 秒` 才為 `true`；同分、剛好 1 秒或更小的差距均為 `false`，不因路徑 ID 不同而誤報。
- 原路線經過加成中的 edge 時才回傳 `queue_baseline`（原路線 edge 幾何一起載入），並將該路線上所有 `moderate`、`heavy` 攝影機以同一快照填入 `queue_baseline.queue_cameras`。否則回 `null`。改道後建議路線可能完全繞開該鏡頭，地圖仍須能由原路線點開依據；marker 以 `camera_id` 去重、加時線依 `approach_edge_id` 判斷，每條路線均保留該鏡頭於該進入路段的貢獻；不將原路線的延遲算進建議路線。

### D8. 執行緒與事件迴圈

- `queue.event` 是單向事件，不等 HTTP 回覆。`_record_deadline(msg)` 只為 `*.request` 計算期限；`queue.event` 的 `deadline=None` 一路傳入 `_invoke()`，不受 dispatcher 或執行緒池內的請求 TTL（預設 30 − 2 = 28 秒）丟棄。既有 chat／route／geocode 請求的逾時行為不變。
- `queue.event` 在 `_POOL_SIZES` 使用一條執行緒。handler 依 `kafka-messaging` 驗證 key、全部 13 個必填欄位及 `cycles` 子欄位（含非空 `name`、與 `camera_id` 一致的相對 `snapshot_url` 或離線 `null`）。有誤記 WARNING 並略過。通過後以 `_run_async()` 排回 FastAPI 主迴圈，與 VD 套用、路線搜尋依序執行。
- 寫入時以 UTC 比較 `observed_at`：不晚於該鏡頭最新已接受時間、或距今超過 `QUEUE_STALE_S`（預設 300 秒）的事件不生效。延遲 45 秒但仍有效且較新的 `offline` 立即移除該鏡頭的加成；其後補送的舊 `congested` 不可復活它。保留最新時間供去重，不能靠重送延長效期。
- lifespan 啟動 `run_periodic_queue_expiry()`，每 30 秒呼叫一次 `expire_stale()`。只有 `clear`、`queued`、`congested` 逾時才轉 `stale`，清空連續數、畫面連結與週期，重算受影響 edge；`offline` 維持離線。shutdown 取消並等待工作結束。

### D9. 影像取得只用公開播放頁流程，每次最多 150 秒

- `src/taipei_player.py` 依播放頁的取流程序實作：`GET /live/_api/camera/by-ccd/{ccd_id}` 取得 `fqid`、`name`、`state` → `POST /api/initVideoWithIP` → 每 2 秒 `POST /api/checkVideoStatus`，最多 30 次，等到 `status == "ready"` 取得 HLS `path` → 以 OpenCV 讀取。
- 錄製腳本與單段即時擷取共用 client。先驗證 `duration_s` 是 1–150 的整數，無自動重試或連錄。HTTP 429 只能在上述三個播放頁 API 的回應中判定；HLS 開啟後不從解碼錯誤猜測 HTTP 狀態。
- **阻塞保護**：HTTP 請求、開啟串流及讀幀均設有限期限。以可取消的讀取器或可終止的獨立讀取程序監督阻塞操作，不只在 `read()` 返回後看時鐘。取流開啟後用單調時鐘限制首幀及相鄰影格的等待（`CCTV_FRAME_TIMEOUT_S`，預設 10 秒），首幀起算的片段截止時間若更早就先正常結束。停止或逾時時釋放讀取器，不接受遲到影格，不殘留背景取流。
- **校準用時間**：固定幀率 MP4 遇到漏幀可能壓短時間。錄影 sidecar 的 `capture_offsets_us` 保留每個寫入影格的 `elapsed_s`（標準化播放時間轉整數微秒）。離線檢查先核對片段 ID、筆數、首值 0、嚴格遞增及 0–150 秒；相鄰缺口 ≥ 1 秒足以遮住整個燈色穩定窗，整段不報 P。`capture_time_estimated` 只彙總實際寫入的影格；PTS 遺失、重複、倒退或大幅跳動時，即時模式原有的補時或重設時基可能把缺口縮成一幀，故設為 true 並拒絕校準。標記格式錯誤、有標記卻缺時間序列也拒絕。只有序列的舊片提示時基未核實，兩欄皆缺才顯示 MP4 時間及警告。時間序列不更動人工標註、重播或事件時鐘，但決定片段能否使用：有標註的片段在重播預檢、訓練與評估前套用同一套檢查，並要求每幀的 MP4 時間與擷取時間相差不超過片長的 5%（沿用重播速度的容許值）。否則校準得到的 `C` 是真實秒數，重播量到的 `Δ` 卻是壓縮或拉長後的秒數，連續判斷與加時都會錯。沒有時間序列的舊片與合成素材無從比對，照常接受。
- **來源結束原因**：worker 依 D12 發出一次 `offline`；獨立錄製腳本只在錄滿時成功，錯誤時以非零 exit code 回報，已有影格則保留影片並在 sidecar 記 `truncated: true` 及 `reason`。

  | 原因 | 情況 |
  |---|---|
  | `camera_not_responding` | `by-ccd` 回傳的 `state` 不是 `Responding` |
  | `rate_limited` | `by-ccd`、`initVideoWithIP` 或 `checkVideoStatus` 回 HTTP 429 |
  | `poll_timeout` | 輪詢 30 次仍未 `ready` |
  | `stream_open_failed` | 其他 HTTP／連線或開啟錯誤、HLS 提前讀取失敗、重播檔案損壞；單憑 `read()` 失敗不推定正常結束 |
  | `frame_timeout` | 連續 `CCTV_FRAME_TIMEOUT_S`（10 秒）沒有新影格 |
  | `segment_ended` | 即時擷取達到 `duration_s`，或讀取器明確證實自然結束 |
  | `stopped` | API 停止、切換重播清單，或被即時擷取取代 |

- **優先順序**：同一攝影機只有一個來源。即時擷取可取代重播；取流啟動中或擷取中不接受另一個來源（409）。結束或啟動失敗都回 idle，不自動恢復重播。API 驗證失敗不切換任何來源。
- 正常結束也發布 `offline`，讓消費端收到後立刻移除該攝影機的加成，不必等待逾時。

### D10. 去識別化、資料與模型權重存放

- 辨識畫面端點只回傳處理過的單張 JPEG：對 `person` 框與車輛框下方 35%（車牌常見位置）套用高斯模糊。原始影片不經 HTTP 提供。
- 原始片段放在 repo 根目錄 `data/cctv/clips/`（已被 `.gitignore` 的 `data/` 排除）。標註 CSV、切分檔、決策樹模型、評估報告放在 `backend/cctv-service/`，納入版控。
- YOLO 權重：`*.pt` 加入 `.gitignore`。Dockerfile 在建置時下載 `yolo26n.pt` 到 image 內，`YOLO_WEIGHTS` 指向該路徑，容器執行時不需要連網下載。本機開發第一次執行時由 Ultralytics 自動下載。
- CPU 版 PyTorch：以 `uv add torch torchvision --index pytorch-cpu=https://download.pytorch.org/whl/cpu` 加入，並把該 index 設為 `explicit = true`，只有 `torch`、`torchvision` 從這個 index 安裝。在 `.gitignore` 加 `!backend/cctv-service/uv.lock`，提交 lock 檔並驗證 Windows、Linux 都解析成 CPU 版，Docker 建置用 `uv sync --frozen`。

### D11. 回堵詳情面板與辨識畫面代理

- `src/App.tsx` 掛載 `QueueDetailPanel`，由選中路線與 `queueBaseline` 內的鏡頭查找 `selectedQueueCameraId`。有比較物件就合併兩者的鏡頭，即使恰差 1 秒、路徑不同但 `rerouted=false` 也能點選原回堵路段；只有虛線與改道文案依 `rerouted` 決定。`setCurrentRoute`（含聊天回應）、`setSelectedRouteIndex`、`setOriginMarker`、`setDestMarker` 和起訖文字改變時的 `setOriginText`、`setDestText` 都同步清空選擇；相同文字不重置。狀態與車程來自上次查詢，不自動推播；Demo 每次觀測都重查同一組起訖點。
- `RouteSummary` 分列所選路線的行駛、途中號誌節點數 × 每節點秒數、CCTV 加時，零秒也顯示；明細缺失時不猜測。`trafficLevel` 控制地圖顏色與車流文案，面板另列消散狀態與該鏡頭實際貢獻，僅勝者著色路段；舊訊息才依 `state` 著色。
- `offline`、`stale` 的 `snapshot_url` 為 `null`，不發圖片請求。其他狀態的 `queue_cameras[].snapshot_url` 為相對路徑 `/cctv/cameras/{camera_id}/snapshot.jpg`。
- 面板加上 `?observedAt=<事件時間>`（URL 編碼，兩種代理均保留查詢參數）。每台攝影機除了最新影格，只保留最近一次綠燈結束的去識別化定格與事件時間，發布前一起更新。參數匹配才回該定格；被取代、已停止或切換來源回 404，前端提示重查，不拿其他畫面代替。僅不帶參數的預覽端點回最新影格。
- **操作與展示分開**：Compose 將 `cctv-service` 加入 `traffic-net`，僅發佈 `127.0.0.1:8010:8010`。操作者在主機直接呼叫 `http://127.0.0.1:8010` 的控制 API。即使 `FRONTEND_BIND` 開放給其他裝置，前端也只能讀取去識別化的畫面。
- Vite 與 nginx 都只轉送 `GET /cctv/cameras/{camera_id}/snapshot.jpg`（單一合法 ID），去掉 `/cctv` 並保留查詢字串。其他 `/cctv/` 路徑或方法由代理直接回 404，不得轉送或落入 SPA fallback。Vite 指向 `http://127.0.0.1:8010`。
- nginx 僅在放行的快照路徑內以 `resolver 127.0.0.11 valid=10s ipv6=off` 與變數 `set $cctv_upstream http://cctv-service:8010` 延後解析；用 `rewrite` 去前綴後交給不帶 URI 的 `proxy_pass $cctv_upstream`。`frontend` 不依賴 cctv-service 啟動；若上游不存在，只有合法快照請求回 502，頁面與 `/api/` 維持可用。
- **替代方案**：由 main-service 代理圖片：多一層轉送，main-service 也沒有其他理由需要知道 cctv-service。影像放進 Kafka 事件則會讓每筆訊息變大數十 KB。

### D12. cctv-service 啟動與 worker 生命週期

- 設定檔無效：服務啟動失敗（錯誤訊息含 `camera_id` 或設定列序號與欄位）。
- 模型檔不存在：服務照常啟動，`model_loaded: false`；所有 worker 保持 idle、不自動重播，重播與即時擷取 API 回 503。
- `CCTV_MODE=replay`（預設）且模型已載入：只對 `replay_clips` 非空、檔案齊備且符合 D2 的攝影機循環播放；條件不符者記 WARNING 並保持 idle，不發布事件。`CCTV_MODE=idle` 一律等 API 指令。
- **停止與切換**：控制命令按攝影機序列化。API 只送命令，不直接發布。worker 收到停止要求後不再接新影格，丟棄尚未提交的判讀，等已提交的發布排定順序、結束讀取並清理狀態，再由同一 worker 送出該來源唯一且最後一筆 `offline`（`reason=stopped`）。`observed_at` 必須嚴格晚於同鏡頭前一筆；在完成發布嘗試前不確認停止、不啟動新來源。Kafka 故障記 ERROR，消費端靠 D8 到期；HTTP 200 表示 worker 已停止，不代表消費端已收到。
- 已停止的攝影機再 stop 回 200，不發事件。重播切重播先預檢整份新清單，舊來源停止確認後從全新狀態開始新清單，回 200。停止要求與來源自行結束競爭時，第一個進入結束流程的原因生效，不重發。
- **即時啟動**：驗證通過、舊來源已停止且 worker 接手後，`live-segment` 回 202，`source=live` 包含取流中。若取流未成功，worker 仍以 `source=live` 發一筆含實際原因的 `offline`，`GET /cameras` 顯示 `source=idle`、`state=offline`、`last_reason` 與 `observed_at`；新來源接手時清除舊原因、影格與判讀。停止取流中的 worker 同樣走上述停止流程。

## Risks / Trade-offs

- [播放頁取流 API 是非公開介面，可能改版或加強限流] → 錄製與服務端都在失敗時明確回報；Demo 與驗收只依賴已錄好的片段，不依賴即時取流。
- [單段未必看到兩輪] → 依 D4 優先挑短週期路口，必要時使用校準過的相接片段；Demo 用至少三輪，循環後不沿用上一輪的計數。
- [錄製工作量] → 假設起錄相位均勻、暖機 1 秒、綠燈 30 秒且無中斷，150 秒片段平均可用週期數為 `(150 − 1 − 30) / P`。`P=90` 或 `120` 秒時分別約 1.32 或 0.99 個，60 個樣本的基準量約為 46 或 61 段（向上取整），不是保證；以實際通過標註驗證的週期數為準。
- [CPU 推論速度不足] → 預設 `CCTV_PROCESS_FPS=5`、YOLO 用 nano 權重（預設 `yolo26n.pt`，可用 `YOLO_WEIGHTS` 覆寫）；Deep SORT 的 `max_age` 依處理 FPS 換算成約 2 秒。
- [追蹤 ID 切換造成剩餘車數高估] → 使用 Deep SORT 外觀特徵（`embedder="mobilenet"`）降低切換；MAE 直接量測這個誤差，決策樹也能吸收部分偏差。
- [CCTV 畫面解析度低或角度不佳，機車辨識差] → 選攝影機時先確認畫面涵蓋停止線與停等區；評估報告列出各車種的已確認追蹤數量，並人工檢視誤判週期的原因，作為後續微調的依據。
- [測試集正類只有 5 個時 F1 波動大（錯 1 個就差約 0.1）] → 報告同時列出 TP／FP／FN 數量，讓讀者看得到樣本數；錄製時盡量讓測試集有 8 個以上未消散週期。
- [三級時數是用於比較的估計，不是實測延誤] → 計畫書已註明車程差只用於比較路線；`QUEUE_PENALTY_CYCLES` 可調整。
- [cctv-service 的 image 很大（PyTorch）] → 依 D10 使用 CPU 版 PyTorch，並只在 cctv-service 安裝。
- [Kafka handler 與 VD 重算同時更新權重] → 依 D8 都排在主事件迴圈上執行；路線規劃依 D7 在第一個 await 前取快照。

## Migration Plan

1. 部署順序：先由 `kafka-init` 建立 `queue.event` → 更新 multiagent-service（沒收到事件時行為不變）→ 更新 main-service DTO 與前端（新欄位皆有預設值）→ 最後啟動 cctv-service。
2. Rollback：停掉 cctv-service 即可（nginx 不受影響，見 D11）。未收到結束事件時，最後一筆有效週期超過 `QUEUE_STALE_S` 後於下一次檢查退回基礎權重（正常排程下預設最多約 330 秒），保留灰色 `stale` 標記。若要完全停用，將 `queue.event` 從 `KAFKA_SUBSCRIBE_TOPICS` 移除並重啟 multiagent-service，回堵欄位恢復 `0`、`[]`、`null`。
3. 不涉及 DB migration。

## Open Questions

- `checkVideoStatus` 回傳的 `path` 是絕對 URL 還是相對路徑？實作時以實際回應確認；相對路徑以播放頁 URL 為基準解析。
- 選定的攝影機畫面能否看到號誌燈？看不到的話，單段即時擷取無法使用（重播 Demo 不受影響），需要換一支攝影機或只保留重播模式。
- 候選路口中有沒有號誌週期約 ≤ 90 秒、畫面又涵蓋停止線的？沒有的話 Demo 改用 D4 選項 B 的串接片段。

第一項已確認為相對路徑。後兩項尚未確認，由 `validate-cctv-field-footage` 處理。
