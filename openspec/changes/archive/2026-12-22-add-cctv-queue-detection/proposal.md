## Why

路徑規劃目前只靠 TDX 車輛偵測器（VD）車速估算車程，再對號誌路口加固定停等時間。VD 量的是車輛通過偵測器當下的速度，路口排隊時停著的車量不到；只看排隊車數，又分不出是一般等紅燈（一個綠燈就能消化），還是綠燈結束後仍消化不完的持續回堵。這個 change 是「智慧加工系統」期末專題（計畫書：`outputs/cctv-final-proposal/CCTV路口回堵_期末專題計畫書.html`）的實作範圍：以 TDX 提供的臺北市路口 CCTV 影像辨識回堵，依轉綠原車列與連續未消散次數給予三級通行時間加成（採用後續確認的新版規則），並讓調度人員看得到改道依據。

**範圍調整（2026-12-22）**：本 change 完成程式與整合流程，並以標明的模擬素材展示。實拍選點、資料集、MAE／F1 評估與實拍 Demo 移至 `validate-cctv-field-footage`；在那之前**沒有辨識準確度數據**，正式攝影機清單維持空白。

## What Changes

- **新增 `backend/cctv-service/`**（Python、FastAPI、`uv` 管理）：讀取路口影像、以 YOLO 辨識車輛、Deep SORT 追蹤綠燈開始時的原車列、決策樹判讀該週期是否消散，並維護「連續未消散週期數」狀態。
- **影像來源**：
  - 以 TDX `basic/v2/Road/Traffic/CCTV/City/Taipei` 列出臺北市 CCTV（座標、道路、方向）供選定攝影機。
  - 錄製腳本沿用臺北市公開播放頁的取流程序，**每次只錄 1–150 秒**，不自動重試或連續重錄。只有播放頁 API 明確回 HTTP 429 才報限流；HLS 開啟後按讀取失敗或影格逾時處理，阻塞時也能停止，已錄部分標明中斷原因。新錄影的本機 sidecar 另附 `capture_offsets_us` 與 `capture_time_estimated` 供離線校準檢查缺幀與時基跳變，舊片可缺，非 BREAKING。有標註的片段若 MP4 時間與擷取時間不符，重播、訓練與評估都會拒絕。
  - Demo 與驗收重播標註過的片段；單段即時擷取通過預檢後可取代重播。每次換段先暖機 1 秒，排除暖機中起始或不完整的綠燈，無可用週期的片段明確標記、不計入樣本。
- **連續週期判斷**：校準尖峰與離峰的週期設定 `C`，只串接同設定、同一輪播放且綠燈起點影片時間差符合 `0.75C < Δ ≤ 1.5C` 的判讀。漏輪、循環或換時制時重置連續數與週期紀錄。優先選短週期路口，不足時以相接片段備妥至少 3 個連續未消散週期供 Demo；連續 2 輪判定 `congested`，與車流分級分開。
- **新增 Kafka topic `queue.event`**：每次判讀後發一筆事件。來源中斷、停止、切換、即時啟動失敗或正常結束時，只有 worker 可在收尾後送出該來源最後一筆 `offline`，避免遲到判讀把加成加回。
- **multiagent-service 回堵感知路徑規劃**：
  - 訂閱 `queue.event`，把攝影機對應到路網中進入該路口的路段（approach edge）。第一週先核對道路方向及端點，排除路口內部連接線。
  - 以最近一輪轉綠時的原車列分級：0–1 輛且已清空不加時，2–7 輛或首次未消化加 ¼ 週期，≥ 8 輛或連續 ≥ 2 輪未消化加 1 週期。高等級優先；首輪尚無實測週期時預設 120 秒。多支鏡頭共用路段只取最大一份。VD 重算後重新疊加，不會洗掉或累加。
  - `queue.event` 不套用請求 TTL，依事件的 `observed_at` 判斷順序與時效。收到有效 `offline` 立即移除該鏡頭的加成；超過 300 秒未更新則由每 30 秒的檢查移除。其餘鏡頭仍生效，沒有其他加成時回到 VD 基礎權重。
  - 路線結果附上每條路線的回堵延遲、沿線攝影機狀態，以及「不考慮回堵時的原路線」在回堵下的車程，用來比較改道前後。比較時與 `estimated_time_min` 使用同一個成本模型（`route_cost_hours()`），並在規劃開始時固定一份加成快照，同一筆回應的數字彼此一致。
- **`route.response` 新增欄位**（向後相容，**非 BREAKING**）：`routes[].queue_delay_min`、`routes[].queue_cameras`、頂層 `queue_baseline`，並附 `routes[].time_breakdown` 和各鏡頭的 `traffic_level`、`approach_edge_id`、`penalty_seconds`，不更動 `queue.event`。
  - multiagent-service 一律輸出前三個欄位，沒有回堵資訊時分別為 `0`、`[]`、`null`。比較物件另帶 `queue_baseline.queue_cameras`，即使建議路線繞過攝影機，仍可從原路線查看依據。
  - 經過回堵路段時，`routes[].estimated_time_min` 會包含回堵延遲；沒有 `queue.event` 時數值與本 change 之前相同。
  - main-service DTO 同步新增欄位與 snake_case 別名，舊訊息缺欄位時用預設值；舊版 consumer 因 `ignoreUnknown` 會忽略新欄位。
  - `chat.response.route_payload` 是完整的路線結果，也會帶到這些欄位；chat agent 送給 DeepSeek 的路線摘要（`_ROUTE_SUMMARY_KEYS` 白名單）不變。
  - 順帶在 `kafka-messaging` spec 補上程式已有、spec 尚未記載的 `routes[].coordinates`、`polyline`、`parking_status`。
- **前端**：摘要分列行駛、途中號誌（維持每個節點 20 秒）與 CCTV 加時；地圖依車流等級著色，點選攝影機或回堵路段，顯示去識別化畫面、最多兩個有效週期的排隊／剩餘車數及改道前後車程。地址文字變動、重新選點、查詢或切換路線時清除舊面板。
- **資料集與驗收工具**：定義每週期標註格式、開發集／測試集以錄製片段（`session_id`）為單位切分，相接的 Demo 素材同組、決策樹訓練腳本，以及計算剩餘車數 MAE（目標 ≤ 2 輛）與回堵 F1（目標 ≥ 0.80）的評估腳本。
- **部署**：
  - `infra/docker-compose.yml` 新增 `cctv-service`，只發佈到 `127.0.0.1:8010` 供本機操作，其他服務都不依賴它。
  - `kafka-init` 建立 `queue.event`；multiagent-service 的 `KAFKA_SUBSCRIBE_TOPICS` 加入 `queue.event`。
  - 前端 nginx 與 Vite dev proxy 只轉送辨識快照的 GET 請求，保留指定判讀時間的 `observedAt`，不轉送攝影機控制指令。nginx 在請求時才解析 cctv-service，所以 cctv-service 沒啟動也不影響前端。
  - 不改任何 DB schema。

## Capabilities

### New Capabilities

- `cctv-video-source`：TDX CCTV 清單查詢、攝影機設定檔（車道多邊形、停止線、號誌燈 ROI、路口座標、進入方向、號誌週期）、播放頁取流 client、150 秒上限的片段錄製、播放清單重播與單段即時擷取、來源結束原因。
- `cctv-queue-analysis`：YOLO 車輛辨識與車道過濾、Deep SORT 追蹤原車列、號誌相位來源（重播用標註檔、即時擷取用號誌燈 ROI）、每週期特徵計算、決策樹判讀、以影片時間判斷連續的狀態機、`queue.event` 發布、去識別化辨識畫面端點、啟動行為與 Demo 控制端點。
- `queue-aware-routing`：multiagent-service 消費 `queue.event`、攝影機到 approach edge 的對應、通行時間加成與移除、加成快照與改道前後比較、路線結果中的回堵欄位。
- `cctv-dataset-evaluation`：週期標註格式、開發／測試集切分規則、決策樹訓練、MAE 與 F1 評估與報告，以及準確度只能引用實拍資料的規則。

### Modified Capabilities

- `kafka-messaging`：topic 清單加入 `queue.event` 及其事件契約、事件和請求的逾時區別；`route.response` 的 `routes[]` 新增 `time_breakdown`、`queue_delay_min`、`queue_cameras`（含 `traffic_level`），頂層新增 `queue_baseline`（含原路線的回堵攝影機），並補記既有的 `coordinates`、`polyline`、`parking_status`；`chat.response.route_payload` 的 schema 加入 `queue_baseline`。
- `main-service-rest-api`：`RouteResponse` / `RouteItem` DTO 新增回堵欄位，並同時接受 snake_case 與 camelCase 反序列化。
- `frontend-demo-app`：Vite dev proxy 加入辨識快照 GET 路徑；地圖顯示 CCTV 標記與回堵路段；路線摘要顯示三項時間明細；新增回堵詳情面板與正式環境 nginx `/cctv/` 代理。
- `service-structure`：新增 `cctv-service` 服務結構要求；修正 multiagent-service 預設訂閱清單的描述，與程式及 `kafka-messaging` 一致（`chat.request,route.request,geocode.request`），並註明部署端以環境變數加入 `queue.event`。

## Impact

- **新程式碼**：`backend/cctv-service/`（服務、腳本、攝影機設定、標註檔）。決策樹模型與評估報告的產生工具已完成，檔案尚未產生，見上方範圍調整。
- **multiagent-service**：
  - 新增 `src/agents/queue_overlay.py`（進入路段對應及 `QueueAwareWeightProvider`，包住現有 `TaipeiWeightProvider`）與第一週核對用的 `scripts/check_cctv_approach.py`。
  - 修改 `main.py`：改用包裝後的 provider，並啟動逾時檢查背景工作。
  - 修改 `src/kafka/consumer.py`：`TOPIC_HANDLERS` 加入 `queue.event`、`_POOL_SIZES` 設為 1、`_record_deadline()` 只處理請求，並補全路線錯誤回應的 `queue_baseline: null`。
  - 修改 `src/agents/routing.py`：`plan_optimal_route()` 取加成快照、附上回堵欄位與改道前後比較。
  - 修改 `src/mcp_servers/routing_tool.py`：`RouteItem` / `RouteResponse` 新增欄位。
- **main-service**：`kafka/RouteDtos.kt` 新增欄位與 `@JsonAlias`；擴充既有的 `RouteDtosTest.kt`。
- **frontend**：
  - 修改 `src/App.tsx`、`src/types/api.ts`、`src/store/index.ts`、`src/components/MapView.tsx`、`src/components/RouteSummary.tsx`。
  - 新增 `src/lib/queueOverlay.ts`（地圖疊加資料的純函式）與 `src/components/QueueDetailPanel.tsx`。
  - `nginx.conf`、`vite.config.ts` 僅代理 `GET /cctv/cameras/{camera_id}/snapshot.jpg`。
- **infra**：`infra/docker-compose.yml`（新服務、topic、環境變數）；根目錄 `.gitignore` 加入 `*.pt` 與 `!backend/cctv-service/uv.lock`；`README.md` 說明本機控制埠與前端快照路徑。
- **新相依套件**（只在 cctv-service）：`ultralytics`、`torch` 與 `torchvision`（CPU 版，經 `explicit` 的 uv index 安裝）、`deep-sort-realtime`、`opencv-python-headless`、`scikit-learn`、`confluent-kafka`、`fastapi`、`uvicorn`、`httpx`。
- **新環境變數**（皆有預設值；未設定時，沒有 `queue.event` 就沒有加成，行為與本 change 前相同）：
  - cctv-service：`CCTV_MODE`、`CCTV_CLIPS_DIR`、`CCTV_PROCESS_FPS`、`CCTV_FRAME_TIMEOUT_S`、`YOLO_WEIGHTS`；另沿用既有的 `KAFKA_BOOTSTRAP_SERVERS` 與 `TDX_CLIENT_ID` / `TDX_CLIENT_SECRET`。
  - multiagent-service：`QUEUE_STALE_S`、`QUEUE_PENALTY_CYCLES`、`QUEUE_DEFAULT_CYCLE_S`。
- **新設定檔欄位**：攝影機設定 `config/cameras.json` 必填 `cycle_length_s`；重播片段 sidecar 可覆寫該時段的 `cycle_length_s`，並以 `no_valid_cycle: true` 區別人工確認無樣本與漏標。
- **相依的既有工作**：
  - 這份規格以撰寫時的工作區為準。相較 `188a139`，路線成本與幾何（`route_cost_hours()`、`load_edge_geometries()`、`polyline`、`parking_status`）、consumer 執行緒池與期限、聊天摘要白名單、地址文字 setter 及部分測試屬於另批尚未提交的修改，不包含在本規格提交內。從該基準另開 checkout 實作前，須先整合或確認這些前置變更，不能直接假設基準已有。
  - 沿用 `taipei-opendata-rebuild`（程式已實作、change 尚未 archive）引入的 `WeightProvider` 介面與 `RoadGraph.update_weight(edge_id, new_weight)`。
  - 回堵加成在基礎權重套用**之後**疊加，因此與尚未實作的 `tune-eta-signal-density`（在 `apply_to_graph()` 內乘路口密度係數）相容。
  - 那兩個 change 的權重公式，在本 change 之後描述的是「基礎權重」；回堵中的 approach edge 權重另加上加成。歸檔時須一併核對 `astar-routing` 與 `weight-provider` 的權重公式，避免後歸檔的變更覆蓋加成語意（見 design D5）。
- **限制**：臺北市公開播放頁每次載入限看 150 秒，影像需分段錄製；長期連續介接須另向臺北市交通管制工程處申請，不在本 change 範圍內。改道前後的車程差只用來比較候選路線，不代表實際可節省的時間。
