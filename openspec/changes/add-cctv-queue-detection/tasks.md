## 1. cctv-service 骨架與部署設定（第 1 週）

- [x] 1.1 對照 proposal 的前置變更：確認成本模型、路線幾何、consumer 期限與執行緒池、聊天摘要白名單、前端地址 setter 及相關測試均已整合；若只有 `188a139` 的程式碼，先處理缺少的前置變更再接入 CCTV
- [x] 1.2 建立 `backend/cctv-service/`：`uv init`；先以 `uv add torch torchvision --index pytorch-cpu=https://download.pytorch.org/whl/cpu` 加入 CPU 版 PyTorch，並在 `pyproject.toml` 該 `[[tool.uv.index]]` 加上 `explicit = true`；再以 `uv add` 加入 `fastapi`、`uvicorn`、`ultralytics`、`deep-sort-realtime`、`opencv-python-headless`、`scikit-learn`、`confluent-kafka`、`httpx`，`uv add --dev pytest`；確認 `uv.lock` 中 `torch`、`torchvision` 來自 CPU index；建立 `main.py`、`src/`、`scripts/`、`config/`、`dataset/`、`models/`、`reports/`、`tests/`
- [x] 1.3 `main.py` 建立 FastAPI app（title 含 `cctv-service`、port 8010）與 `GET /health`（`status`、`service`、`model_loaded`、`cameras`）
- [x] 1.4 撰寫 `backend/cctv-service/Dockerfile`（參考 multiagent-service 的 uv 寫法，`uv sync --frozen`；建置時以 `uv run` 預先下載 `yolo26n.pt` 到 image 內，並設定 `YOLO_WEIGHTS` 指向它），並撰寫 `README.md`，說明一律以 `uv run` 執行服務、腳本與測試
- [x] 1.5 根目錄 `.gitignore` 加入 `*.pt`，並在 `uv.lock` 忽略規則後加入 `!backend/cctv-service/uv.lock`，納入 lock 檔供乾淨建置；確認已排除 `backend/cctv-service/.venv/`；原始片段放在已被排除的 `data/cctv/clips/`
- [x] 1.6 `infra/docker-compose.yml`：新增 `cctv-service` 服務（加入 `traffic-net`、port `127.0.0.1:8010:8010`、`KAFKA_BOOTSTRAP_SERVERS: kafka:29092`、唯讀掛載 `../data/cctv/clips` 為 `CCTV_CLIPS_DIR`、只依賴 `kafka-init`）；`kafka-init` topic 清單加入 `queue.event`；`multiagent-service` 的 `KAFKA_SUBSCRIBE_TOPICS` 改為 `chat.request,route.request,geocode.request,queue.event`；確認 `frontend` 與 `multiagent-service` 都沒有 `depends_on` cctv-service
- [x] 1.7 `frontend/nginx.conf` 與 `frontend/vite.config.ts` 依 D11 僅代理合法的快照 GET，去除 `/cctv` 前綴、保留 `observedAt`，拒絕其他路徑與方法。nginx 採 Docker resolver 與變數在請求時解析。根目錄 `README.md` 說明本機控制埠與前端僅提供快照

## 2. 影像來源（第 1 週）

- [x] 2.1 `src/config.py`：載入並驗證 `config/cameras.json`（檢查 `camera_id` 唯一且符合事件路徑格式、`name` 非空白，必填欄位含 `cycle_length_s` > 0、`approach_bearing_deg` 在 `[0, 360)`、`lane_polygon` ≥ 3 點、`stop_line` 兩點、`upstream_side_point` 不在線上），錯誤訊息含 `camera_id`（缺少時以設定列序號代替）與欄位名；測試 `tests/test_config.py` 涵蓋「設定有效」「設定無效」
- [x] 2.2 `scripts/list_tdx_cctv.py`：取得 TDX token、呼叫 `basic/v2/Road/Traffic/CCTV/City/Taipei`、輸出 CSV 並由 `VideoStreamURL` 解析 `ccd_id`；缺憑證時不發網路請求；測試 `tests/test_list_tdx_cctv.py`（`ccd_id` 解析、缺憑證）
- [x] 2.3 `src/taipei_player.py`：實作播放頁取流程序（`by-ccd` → `initVideoWithIP` → 每 2 秒輪詢 `checkVideoStatus` 最多 30 次），回傳 HLS 絕對 URL；相對 `path` 以播放頁 URL 解析；以不同例外回報 `camera_not_responding`、`rate_limited`、`poll_timeout`、`stream_open_failed`，每次請求都設定逾時，失敗不重試；輪詢間隔可注入以便測試；實作時以實際回應確認 `path` 格式（design 待解問題）
- [x] 2.4 測試 `tests/test_taipei_player.py`（mock HTTP）：取得串流且次數正確、相對 `path` 解析、`state` 非 `Responding`、三個 API 分別回 429、輪詢超時、其他非 2xx、無效回應及連線逾時；錯誤後不重試
- [x] 2.5 `scripts/record_cctv_clip.py`：只接受 1–150 整數秒且先驗證再取流；錄一段到 `<CCTV_CLIPS_DIR>/<camera_id>/<session_id>.mp4`，寫同名 sidecar JSON（含帶時區的首幀時間、實際長度、`truncated` 等）。HTTP 取流失敗或無首幀不留檔；中途讀取失敗或影格逾時保留影片並標 `truncated: true` 與 `reason`
  - `tests/test_record_clip.py`：正常錄製、無效長度、攝影機未回應、取流 API 限流、取流或首幀失敗、部分錄製中斷、完成不連錄。驗證中途失敗不推測為 429、錯誤 exit code 與 sidecar 內容。
- [x] 2.6 `src/sources.py`：
  - 共用有界讀取器供錄製與服務使用：開啟及首幀等待有期限，可取消阻塞讀取；單調時鐘判斷 10 秒影格逾時（`CCTV_FRAME_TIMEOUT_S`）、首幀起的片段截止與 stop，最早者優先，釋放資源且不接收遲到影格。
  - `ReplaySource`：整份預檢（檔案、sidecar、拍攝順序、不重疊、有效 `C`、標註／無樣本標記）；以原速循環，傳 `wall_time` 與 `media_time`（`started_at` + 影格相對時間戳），區分換段與循環通知，讀取失敗報 `stream_open_failed`。
  - `LiveSegmentSource`：1–150 整數秒，`media_time = wall_time`。達時限或可確認的自然結束才報 `segment_ended`，不續接；讀幀失敗與影格逾時分開處理。依 design D9 回報全部 7 種結束原因。
- [x] 2.7 `tests/test_sources.py` 注入時鐘、假 player 與可阻塞讀取器：重播速度 ±5%、換段與循環時的時間、缺檔、清單預檢失敗、重播損壞、開啟失敗、首幀／中途逾時、卡住時可停止且無殘留讀取、HLS 提前失敗、片段期限先到、即時正常結束及無效長度

## 3. 選點、資料蒐集與標註（第 1 週）

- [ ] 3.1 執行 `uv run python scripts/list_tdx_cctv.py --out <path>`，對照 VD 車速挑選候選路口；檢查停止線、停等區、號誌能見度。分別量測尖峰與離峰的相鄰綠燈起點間隔 `P`，優先挑約 ≤ 90 秒的路口
- [ ] 3.2 為選定鏡頭填寫 `config/cameras.json`（車道、停止線、上游點、號誌 ROI、路口座標、行進方位角、`cycle_length_s`）。確認各時段 `0.75C < P ≤ 1.5C`；不符時改用校準後的 `C`、在片段 sidecar 覆寫或換路口。記錄實測值與適用時段，即時擷取限符合攝影機設定的時段
- [x] 3.3 在 `backend/multiagent-service/` 先建立 `src/agents/queue_overlay.py` 的進入路段對應函式（D6），以 `scripts/check_cctv_approach.py` 讀取攝影機設定及 `RoadGraph.from_db()`；用 `uv run python scripts/check_cctv_approach.py` 印出 node、edge ID、路名、方位角、端點座標。對照地圖，若為路口內短連接線則調整座標／方向或換點，再核對一次
- [ ] 3.4 回到 `backend/cctv-service/`，尖峰與離峰分日以 `uv run python scripts/record_cctv_clip.py` 帶參數分段錄製，取得至少 60 個可用週期，涵蓋 `smooth`、`normal_wait`、`congested`。估量見 design 風險段落；Demo 準備至少 3 個連續未消散週期，不足時選取相接片段，確認未跨時制、無重疊且未漏輪
- [ ] 3.5 逐週期填寫 `dataset/labels.csv`；略過首幀後未滿 1 秒開始或跨段的綠燈。整段沒有可用週期時只在 sidecar 標記 `no_valid_cycle: true`，不建立假樣本、不進切分
- [ ] 3.6 依 `session_id` 建立 `dataset/splits.json`：兩組非空且不重複，相接的 Demo 有效片段同組；測試集至少 20 個週期、其中至少 5 個 `uncleared = 1`（盡量 8 個以上），開發集保留兩類
- [x] 3.7 `src/dataset.py` 與 `tests/test_dataset.py`：驗證標註時間與暖機邊界、數值、重複鍵、相位重疊、無樣本標記衝突、總數 ≥ 60、三種情境、分組與標註集合一致、跨組與測試集規模；失敗指出列號或 `session_id`。重播預檢只檢查清單相關片段，不要求完整訓練集掛載

## 4. 辨識、追蹤與週期指標（第 2 週）

- [x] 4.1 `src/detector.py`：以 `YOLO_WEIGHTS`（預設 `yolo26n.pt`）辨識 COCO 0/2/3/5/7、信心值 0.3，輸出 Deep SORT 格式 `([left, top, w, h], conf, class_name)`；`person` 另外輸出供模糊使用；依 `CCTV_PROCESS_FPS`（預設 5）抽幀；測試 `tests/test_detector.py`（以假模型測類別過濾與抽幀）
- [x] 4.2 `src/tracker.py`：包裝 `DeepSort`（`embedder="mobilenet"`、`max_age` 依處理 FPS 換算約 2 秒、`n_init=2`），輸出已確認追蹤的 ID、參考點（框底邊中點）與類別；提供 `reset()` 供換段時重建；測試 `tests/test_tracker.py`（以假偵測確認只輸出已確認追蹤、參考點計算、`reset()` 後不沿用舊追蹤狀態，即使新片段 ID 數字重複也不串接車列）
- [x] 4.3 `src/phase.py`：重播只按 `AnnotationPhaseSource` 讀標註，無樣本片段不送相位；即時只用 `SignalRoiPhaseSource`，穩定 1 秒才切換，回溯穩定首幀的時間與追蹤結果。`tests/test_phase.py` 驗證標註、無樣本、閃動、開頭即綠不誤計、先非綠再綠與切換時間
- [x] 4.4 `src/cycle.py`：依 D3 計算原車列、通過數、剩餘數與比例，記錄起始 `media_time`。每段先追蹤暖機 1 秒；`tests/test_cycle.py` 涵蓋 0.8／1.0 秒的暖機邊界、後到車、通過、失去追蹤、空車列與跨段不完整週期

## 5. 判讀、狀態機與服務端點（第 2 週）

- [x] 5.1 `src/classifier.py`：載入 `models/queue_tree.joblib`，`queued = 0` 直接判為已消散；模型不存在時回報 `model_loaded=false`；測試 `tests/test_classifier.py`
- [x] 5.2 `src/state.py`：依 D4 判定同來源、同輪次、同 `C` 與 `0.75C < Δ ≤ 1.5C`，不連續時清除前值、計數與 `cycles`；`clear`／`queued` 只帶本輪，`congested` 只帶最新兩輪，`offline` 全清。`tests/test_state.py` 覆蓋同段與跨段、80 秒時制漏輪、時制切換、兩端邊界、時間倒退／相同、單輪循環、消散、第三輪截斷歷史及來源結束
- [x] 5.3 `src/publisher.py`：驗證 `queue.event` 的 key、13 欄與時間嚴格遞增；`offline` 帶 7 種 `reason` 之一、`cycles=[]`、連續數 0、`cycle_length_s=null`、`snapshot_url=null`。`tests/test_publisher.py` 驗證各狀態與原因、相同時鐘刻度下的事件順序、Kafka 失敗記 ERROR 且不阻塞收尾
- [x] 5.4 `src/snapshot.py`：繪製車道、停止線、追蹤框與原車列標記，對 `person` 框與車輛框下方 35% 套用高斯模糊後輸出 JPEG；另於發布前原子更新最後一輪的定格與事件時間。`tests/test_snapshot.py` 驗證模糊區域像素改變、定格與最新影格分離、只保留最新一輪、換來源清除
- [x] 5.5 `src/pipeline.py`：每支攝影機一個 worker，串起來源、辨識、追蹤、相位、判讀、狀態、發布與畫面更新；換段重建追蹤器，切換來源前先預檢。控制命令序列化；由 worker 結束讀取、丟棄未提交結果、清理畫面並最後發布一次 `offline`，確認後才能回應停止或啟動新來源
  - `tests/test_pipeline.py`：假來源、可暫停推論與 publisher，驗證換段、循環歸零、重播 A → B、即時取代重播、即時啟動失敗回 idle、停止與未完成推論／已提交事件／自然結束競爭、停止後沒有舊事件或畫面、idle 再停不重發。
- [x] 5.6 在 `main.py` 接入啟動流程（D12）；`tests/test_startup.py` 驗證設定無效、模型缺失、`CCTV_MODE=idle`、可自動重播、含明示無樣本片段、未標註或清單全無樣本時 WARNING 並維持 idle、其他攝影機不受影響
- [x] 5.7 `main.py` 端點及 `tests/test_api.py`：
  - `GET /health`、`GET /cameras`（含 `last_reason`、`source`、`session_id`、`observed_at`）、snapshot 最新畫面、`observedAt` 精確定格、`no-store`、無畫面／過期／A → B 舊連結 404；未知 ID 的 snapshot 和三個 POST（`replay`、`stop`、`live-segment`）逐一驗證 404。
  - `replay`：idle 開始／重播 A → B 回 200、空清單或不合格式的片段 ID 422、缺檔 404、預檢衝突 409，拒絕時原來源不變；`stop` 等 worker 確認才回 200，idle 冪等。
  - `live-segment`：通過預檢回 202、長度越界 422、無 `signal_roi` 409、取流失敗後查到 `idle` 及原因；取流啟動中及進行中再要求重播／即時均 409，模型未載入時兩者均 503。
- [x] 5.8 在 `backend/cctv-service/` 執行 `uv run pytest`，確認服務測試通過

## 6. 訓練與評估（第 2 週）

- [x] 6.1 `scripts/train_queue_classifier.py`：驗證資料集 → 只對 `dev` 片段以標註相位跑流程取得特徵 → 排除偵測為 `queued = 0` 的週期並確認兩類樣本皆有 → 訓練 `DecisionTreeClassifier(max_depth=3, class_weight="balanced", random_state=0)` → 寫出 `models/queue_tree.joblib` 與 `reports/queue_tree.txt`
- [x] 6.2 `scripts/evaluate_queue.py`：只對 `test` 片段跑流程，計算剩餘車數 MAE 與 `uncleared` 正類的 precision / recall / F1、混淆矩陣（TP／FP／FN／TN）、依 `scenario` 分組 MAE、各車種已確認追蹤數量、誤判週期清單，寫出 `reports/evaluation.md` 與 `evaluation.json`，MAE > 2 或 F1 < 0.80 時 exit 1；模型不存在時提示先訓練
- [x] 6.3 `tests/test_train_eval.py`：全量標註只用於完整性與分組檢查，訓練不讀測試影像、不用測試特徵或標籤擬合；測兩類不足、有效片段無法完整讀取、無樣本片段不計分、報告欄位、模型缺失及 PASS／FAIL 的 exit code。新增測試後再執行 `uv run pytest`
- [ ] 6.4 以實際資料執行訓練與評估，把模型、規則文字與評估報告納入版控

## 7. multiagent-service 回堵感知路徑規劃（第 3 週）

- [x] 7.1 擴充 3.3 的 `src/agents/queue_overlay.py`：`QueueAwareWeightProvider(inner, graph)`
  - `rebuild`、`get_speed` 轉呼叫內部 provider；`apply_to_graph` 先套基礎權重、更新 `_base`、再疊加加成。
  - 沿用 3.3 的對應函式：60 m、`has_signal` 優先、方位角 ±35°（處理跨 0°），結果快取；第一次對應時記錄基礎權重。
  - `handle_event()` 在主迴圈依 `observed_at` 略過較舊、重複或已過期的事件，包含離線後的遲到判讀。立即寫回受影響 edge，同一 edge 只取最大加成，同值依 `camera_id` 字典序決定。
  - `expire_stale()` 只讓有來源的狀態過期，保留最新時間，清空週期、連續數與網址並重算其餘鏡頭的貢獻。`snapshot()` 按 D7 複製所有對應 edge、勝者與含巢狀週期的攝影機狀態，不能只保留有加成者。
  - 讀取 `QUEUE_STALE_S`、`QUEUE_PENALTY_CYCLES`、`QUEUE_DEFAULT_CYCLE_S`。
- [x] 7.2 `run_periodic_queue_expiry(provider, interval_s=30)`（放在 `queue_overlay.py`）：每次呼叫 `expire_stale()`，例外只記 log 不中斷迴圈
- [x] 7.3 測試 `tests/test_queue_overlay.py`：
  - 對應：對應成功、方位角跨 0°、方位角不符、對應不到；以合成路網測 3.3 工具列出的候選與正式對應相同。
  - 加成：事件到達立即寫入、第一筆就是 `congested`、防禦性處理 `cycle_length_s=null`、`queued` 至少加 ¼ 週期、稀少且清空才復原；相同 edge 最大值、同值決勝及勝者離線／消散／逾時後改套次大值。
  - VD 重算與時序：新基礎權重加成、重複事件不累加或續期、過期與剛好 300 秒、較舊事件被略過、延遲的 `offline` 立即退場、離線後不變 `stale` 且舊事件不能復活加成。
  - `snapshot()` 包含零加成鏡頭，後續事件或 `cycles` 變動不污染快照；`run_periodic_queue_expiry()` 執行一輪呼叫 `expire_stale()`，單次例外不終止迴圈。
- [x] 7.4 `src/kafka/consumer.py`：註冊 `handle_queue_event`、`_POOL_SIZES["queue.event"] = 1`、維持 `DEFAULT_SUBSCRIBE_TOPICS`；驗證 key、13 欄及巢狀週期，錯誤記 WARNING 並略過；通過後以 `_run_async()` 排回主迴圈。
  - `_record_deadline()` 只處理 `*.request`；擴充 `tests/test_consumer_reliability.py` 透過實際 dispatcher 與 `_invoke()` 驗證延遲 45 秒的 `offline` 仍處理且 `deadline=None`，同齡三種請求仍丟棄，不能只直接測 handler。
  - `tests/test_consumer.py`：已註冊、pool 大小、逐欄缺漏、key 不符、型別／範圍、空白 `name`、錯誤 `snapshot_url`、`cycles` 子欄位與狀態不符、非法 `reason`、時間格式／時區；保留 `traffic.metrics` 未註冊測試。另補齊 `handle_route_request()` 的無效參數、runtime 未就緒與規劃失敗回應 `queue_baseline: null`，逐一驗證。
- [x] 7.5 `main.py`：建立 `QueueAwareWeightProvider(TaipeiWeightProvider(), graph)` 共用於啟動、VD 重算、Kafka runtime 與 `run_periodic_queue_expiry()`，shutdown 取消並等待背景工作。
  - 擴充 `tests/test_main.py`，以假依賴實際進出 lifespan，核對初始重建、套用、註冊、兩個刷新工作引用同一 provider 及取消完成；在 `tests/test_lifespan_integration.py` 確認實際 overlay、過期工作與關閉後無殘留，不只斷言工作數量。
- [x] 7.6 `src/mcp_servers/routing_tool.py`：`RouteItem` 新增 `queue_delay_min`（預設 0.0）與 `queue_cameras`（預設空陣列，使用 `default_factory`）；`RouteResponse` 新增可空 `queue_baseline`（預設 `None`，有值時含原路線的 `queue_cameras`）
- [x] 7.7 `src/agents/routing.py` 的 `plan_optimal_route()`：
  - 在 `find_top_k_routes()` 前取 `snapshot()`（provider 沒有此方法時視為空快照）。
  - 在第一個 await 前，以 `astar(..., weight_overrides={加成 edge: 快照基礎權重}, search_box=最終使用的 bbox)` 算原路線，並以 `route_cost_hours()` 算兩種車程與 `rerouted`（未四捨五入差值 > 1 秒）。
  - 依快照填入每條路線的 `queue_delay_min` 與 `queue_cameras`，按 edge 加總再取小數 2 位，依 `approach_edge_id` 分開判斷，只有勝者記 `penalty_min`、`penalty_seconds`；以實際經過的 edge 幾何或端點填 `approach_coordinates`。把原路線 edge 一併送進 `load_edge_geometries()` 以產生 `queue_baseline.polyline` 及 `queue_baseline.queue_cameras`。
  - 路線規劃不修改 graph；`_ROUTE_SUMMARY_KEYS` 不變。擴充 `tests/test_routing_tool.py` 與 `tests/test_chat_agent.py`，確認路線與 `route_payload` 保留完整回堵資訊，LLM 摘要不含鏡頭、座標或比較物件。
- [x] 7.8 `tests/test_routing_queue.py`（小型合成路網）：正常與回堵路段、共用 edge 只計一次、完全繞開時仍能從原路線找到回堵鏡頭、原路線仍最快、恰差 1 秒、未影響原路線、規劃途中 DB await 期間送入新事件或重算 VD 仍一致、單次規劃不改 graph、未訂閱時欄位為預設值
- [x] 7.9 在 `backend/multiagent-service/` 執行 `uv run --all-extras pytest tests/ -m "not integration"` 與 `uv run --all-extras pytest tests/ -m integration`（需 Docker），確認既有與新增測試通過

## 8. main-service DTO（第 3 週）

- [x] 8.1 `kafka/RouteDtos.kt`：`RouteItem` 新增 `queueDelayMin: Double = 0.0`、`queueCameras: List<QueueCamera> = emptyList()`；`RouteResponse` 新增 `queueBaseline: QueueBaseline? = null`；新增 `QueueCamera`（`snapshotUrl: String? = null`）、`QueueCycle`、`QueueBaseline`（含 `polyline`、`queueCameras` 預設空清單），加 snake_case `@JsonAlias` 及 `@JsonIgnoreProperties(ignoreUnknown = true)`
- [x] 8.2 擴充 `src/test/kotlin/com/potato/mainservice/kafka/RouteDtosTest.kt`：`route.response` 與 `chat.response.route_payload` 的巢狀 snake_case／camelCase、舊版訊息缺欄位、離線畫面 `null` 與空週期、HTTP 序列化為 camelCase；在 `backend/main-service/` 執行 `.\gradlew.bat test`

## 9. 前端（第 3 週）

- [x] 9.1 `src/types/api.ts` 新增 `QueueCycle`、`QueueCamera`（`snapshotUrl` 可空）、`QueueBaseline`（含 `polyline?`、`queueCameras?`）；`RouteItem` 加 `queueDelayMin?`、`queueCameras?`；`RouteResponse` 加可空的 `queueBaseline?`
- [x] 9.2 `src/store/index.ts` 新增 `selectedQueueCameraId` 與 setter；`setCurrentRoute`（含清空、一般結果及 `anchorMarkers`）、`setSelectedRouteIndex`、`setOriginMarker`、`setDestMarker`、`setOriginText`、`setDestText` 都同步清空選擇。`src/store/index.test.ts` 覆蓋六個動作與文字相同時維持原狀的兩個分支
- [x] 9.3 新增 `src/lib/queueOverlay.ts` 與 `src/lib/queueOverlay.test.ts`：狀態顏色、回堵路段、原路線形狀（`polyline` 不足 2 點退回 `coordinates`）、有比較物件即合併兩處鏡頭，marker 以 `cameraId` 去重、線按 `approachEdgeId` 分開（虛線才受 `rerouted` 限制），兼容舊回應
- [x] 9.4 `src/components/MapView.tsx`：畫出 CCTV marker、依等級標色的加時路段、有比較時的原路線回堵鏡頭及 `rerouted=true` 時的原路線虛線，調整視野。點選開啟詳情，事件不應誤觸選點；路線清除後移除回堵圖層。新增 `src/components/MapView.test.tsx`，以替身驗證圖層、點擊、完全繞開時的原路線鏡頭（含恰差 1 秒、無虛線時仍可點選且延遲不重算）、切換與清空
- [x] 9.5 在 `src/App.tsx` 掛載 `src/components/QueueDetailPanel.tsx`：顯示名稱、狀態、0–2 輪有效週期、改道前後車程與「僅供比較」附註。圖片附 URL 編碼的 `observedAt` 指定判讀定格，無 URL 不發請求，載入失敗顯示替代文字；處理離線、過期與關閉
- [x] 9.6 `src/components/RouteSummary.tsx`：顯示選中路線的行駛、號誌與 CCTV 加時明細（缺明細相容舊回應），不重複加入原路線延遲
- [x] 9.7 `src/components/QueueDetailPanel.test.tsx`（`rerouted` true／false、原路線鏡頭、offline／stale、無週期／URL、圖片參數、舊連結 404 不回退與載入失敗、關閉按鈕）與 `src/components/RouteSummary.test.tsx`（有／無延遲、缺欄位）；在 `frontend/` 執行 `npm test` 和 `npm run build`

## 10. 整合驗收與 Demo（第 4 週）

- [x] 10.1 啟動 Compose，確認 `queue.event` 已建立並訂閱、控制 API 僅綁 `127.0.0.1:8010`。Vite 與 nginx 都要驗證快照 GET 保留 `observedAt`、其他 `/cctv/` 路徑及方法（含三個控制 POST）回 404 且未送上游。另不啟動 cctv-service，確認 nginx 照常啟動、合法快照回 502，首頁與 `/api/` 正常
- [ ] 10.2 固定可改道的配送起訖點，分別在各次判讀後重新查詢。先重播正常片段，再切換至至少 3 個連續未消散週期的素材：首輪 1–7 輛未消散加 ¼ 週期（≥ 8 輛加 1 週期）、第二輪與第三輪均加 1 週期；確認改道後可點原路線鏡頭、週期／車程正確，循環首輪回 `queued` 且只見一筆。另操作切換路線、重新選點與編輯起訖文字，確認面板關閉
- [x] 10.3 分開驗收：① 回堵時 POST `stop`，消費端收到 `offline` 後重查，確認立即移除加成、顯示中斷且沒有遲到事件復活；② 重新建立回堵後模擬靜默斷訊（不發 `offline`），超過 `QUEUE_STALE_S` 後等下次檢查再查，確認 `stale`；③ 有 `signal_roi` 時驗證單段即時接受、正常結束發 `segment_ended` 並撤銷該來源的加成，失敗案例用假來源驗證回 idle
- [ ] 10.4 檢視評估報告中的誤判週期，整理原因（遮擋、ID 切換、機車漏檢等），寫入 `reports/error-analysis.md`（`evaluation.md` 每次評估都會重寫）
- [x] 10.5 更新 `references/system-architecture.md` 的架構圖，加入 cctv-service 與 `queue.event`
- [x] 10.6 錄製 Demo 影片（只呈現去識別化的辨識畫面），說明程式與操作流程
- [x] 10.7 歸檔前依 D5 核對 `astar-routing` 與 `weight-provider` 對基礎權重及回堵加成的描述；若相依 change 尚未歸檔，留給最後一次歸檔的核對清單，避免覆蓋已生效的權重規則

## 11. 三級車流與車程明細（追加確認）

- [x] 11.1 保留事件狀態機，依 D5 測試車數臨界、未消散優先序、週期缺值、共用與退場；同一費用用於 A*、排序、ETA 與原路線比較
- [x] 11.2 由同一次查詢產生 `time_breakdown` 與 `traffic_level`，測試 20 秒途中號誌、零鏡頭、改道、等待 DB 期間資料刷新與舊版 route/chat 相容性
- [x] 11.3 前端顯示所選路線三項明細、三級標記與實際加時，測試 30 秒、秒數精度、舊版回應、共用與繞路（包含同鏡頭多進入路段）、斷線狀態
- [x] 11.4 以隔離範例核對三級、改道與撤銷，更新驗收記錄。白天選點及號誌候選值另存，實拍不接正式加時，不抵扣 3.x、6.4、10.2 或 10.4 的現場要求
- [x] 11.5 日間缺幀修正：錄影保留標準化影格時間；以完整、部分中斷、舊片、時間壓縮、錯誤時間序列、缺口達 1 秒以及 PTS 缺失、重複、重設時基的錄影到校準測試，確認時間不可信時不報 P。不改動重播、人工標註或事件語意

## 12. 審查後修正（2026-12-22）

- [x] 12.1 重播預檢、訓練與評估拒絕時間失真的有標註片段，和 `check_cctv_signal.py` 共用 `src/dataset.py` 的 `capture_offsets()`；`tests/test_dataset.py` 涵蓋漏幀、標頭幀率不準、≥ 1 秒缺口、筆數不符、估算時間、5% 內正常、無擷取時間的舊片與無樣本片段。取代 11.5「不改動重播」中關於片段准入的部分，重播時鐘不變
- [x] 12.2 `QueueAwareWeightProvider` 在事件的座標或方位角改變時重新對應進入路段；`tests/test_queue_overlay.py` 驗證舊路段立即釋放、共用路段的其他鏡頭保留、離線事件同樣適用，以及改回原位時基礎權重未被污染
- [x] 12.3 規格與設計改為現行行為：以最後一段道路幾何比對方位角，重複經過進口時每次計入；歸檔核對清單加入 `enforce-car-routing-restrictions`
- [x] 12.4 人工誤判分析改存 `reports/error-analysis.md`，重跑評估不會覆蓋；`tests/test_train_eval.py` 驗證
- [x] 12.5 新增 `.github/workflows/ci-cctv-service.yml`，執行 lock 檢查、lint 與測試；已在 Linux 容器以相同步驟驗證
- [x] 12.6 以三級加時與禁轉路網重錄 10.6 的 Demo 影片，全程標示模擬資料；同一隔離環境端到端驗證 12.1 與 12.2，結果記入 `references/cctv-queue-acceptance.md`。模擬素材不抵扣 3.x、6.4、10.2 或 10.4
