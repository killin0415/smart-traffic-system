## MODIFIED Requirements

### Requirement: Vite dev proxy
`frontend/vite.config.ts` SHALL 在 `server.proxy` 設定 `/api` 轉發到 `http://localhost:8081`，避免在 main-service 加 CORS 設定；CCTV 僅轉發 `GET /cctv/cameras/{camera_id}/snapshot.jpg` 到 `http://127.0.0.1:8010`，去掉 `/cctv` 前綴並保留查詢字串。

#### Scenario: API 請求轉發
- **WHEN** 前端在 dev 模式下發送 `fetch('/api/v1/route', ...)` 或任何 `/api/*` 請求
- **THEN** Vite dev server SHALL 把該請求轉發到 `http://localhost:8081`，並把 main-service 的回應原封轉回瀏覽器
- **AND** 瀏覽器 SHALL NOT 看到 CORS 錯誤

#### Scenario: 辨識畫面請求轉發
- **WHEN** 前端在 dev 模式下請求 `/cctv/cameras/<camera_id>/snapshot.jpg`
- **THEN** Vite dev server SHALL 把請求轉發到 `http://127.0.0.1:8010/cameras/<camera_id>/snapshot.jpg`，保留 `observedAt` 查詢參數

#### Scenario: proxy 設定缺失偵測
- **WHEN** 檢查 `frontend/vite.config.ts`
- **THEN** SHALL 看到 `server: { proxy: { '/api': { target: 'http://localhost:8081', changeOrigin: true } } }` 或等效 TS 設定
- **AND** SHALL 看到僅供 GET 快照使用的 `http://127.0.0.1:8010` 代理與去除 `/cctv` 前綴的設定

### Requirement: 地圖顯示
應用 SHALL 用 react-leaflet 顯示一張 Leaflet 地圖，預設中心為台北車站（25.0478, 121.5170），預設 zoom 14，圖磚來源為 OpenStreetMap (`https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png`)。

#### Scenario: 地圖初始化
- **WHEN** 使用者開啟應用
- **THEN** SHALL 看到台北車站附近的地圖，可拖曳、滾輪縮放

#### Scenario: 顯示路線
- **WHEN** zustand store 內 `currentRoute` 非 null
- **THEN** 地圖 SHALL 畫出選中路線（優先用 `polyline`，不足 2 點才用 `coordinates`）、起終點、測速照相與停車場建議 marker
- **AND** SHALL 為目前選中路線的每個 `queueCameras` 元素畫一個 CCTV marker，依 `trafficLevel` 區分 `light` 綠色、`moderate` 琥珀色、`heavy` 紅色；舊回應缺級別時依 `state`：`clear` 綠色、`queued` 黃色、`congested` 紅色、`offline` 與 `stale` 灰色
- **AND** 新版 SHALL 以實際加時的攝影機顏色畫出 `approachCoordinates` 粗線，共用路段不重疊繪製；舊回應仍畫 `congested` 紅線
- **AND** `currentRoute.queueBaseline` 非 null 時，SHALL 合併 `queueBaseline.queueCameras` 的回堵攝影機及其加時進入路段，不受 `rerouted` 限制
- **AND** `currentRoute.queueBaseline` 非 null 且 `rerouted` 為 true 時，SHALL 以灰色虛線畫出原路線（`queueBaseline.polyline` 有 2 點以上時用它，否則用 `queueBaseline.coordinates`）
- **AND** SHALL 自動 fitBounds 縮放到能涵蓋選中路線、顯示中的原路線與回堵鏡頭

#### Scenario: 繞開鏡頭後仍可檢視回堵原因
- **WHEN** 建議路線完全繞開回堵，該攝影機只出現在 `queueBaseline.queueCameras`
- **THEN** 使用者 SHALL 能點選原路線上的 CCTV marker 或回堵路段開啟詳情，建議路線摘要 SHALL NOT 加入原路線的延遲
- **AND** 同一攝影機出現在兩處時，SHALL 以 `cameraId` 去重、優先採用選中路線的項目

#### Scenario: 同一鏡頭對應不同進入路段
- **WHEN** 原路線與選中路線都經過同一鏡頭，原路線該鏡頭加 30 秒、選中路線的另一條進入路段由其他鏡頭提供最大加時
- **THEN** SHALL 只畫一個該鏡頭的 marker，兩個路段皆依各自的勝者著色，面板分列該鏡頭對兩條路線的貢獻
- **AND** 比對路段時優先用 `approachEdgeId`、舊回應退回幾何；顯示加時與判斷是否畫線優先用 `penaltySeconds`，不可從取小數 2 位的分鐘反推新訊息的秒數

#### Scenario: 走不同路徑但未超過改道門檻
- **WHEN** 原路線慢恰好 1 秒，`rerouted=false`，選中路線不經過原路線的回堵鏡頭
- **THEN** 仍 SHALL 顯示可點選的原路線回堵鏡頭與加時進入路段，SHALL NOT 顯示灰色虛線、宣稱已改道或將原路線延遲計入選中路線

#### Scenario: 清除路線
- **WHEN** 呼叫 `setCurrentRoute(null)` 清除路線
- **THEN** 地圖上 polyline、起終點 marker、測速照相、停車場、CCTV marker、回堵路段與原路線虛線 SHALL 全部清除，回堵詳情面板 SHALL 關閉

#### Scenario: 修改地址造成路線失效
- **WHEN** 編輯起訖文字或重新選點使 `currentRoute` 變為 `null`
- **THEN** SHALL 清除舊路線與回堵圖層並關閉面板，起終點 marker 依目前輸入狀態呈現，SHALL NOT 因清除回堵資訊而丟失新選的點

### Requirement: 路線資訊顯示
應用 SHALL 顯示目前路線的距離、預估時間、測速照相數量、附近停車場列表，以及路口回堵延遲。

#### Scenario: 顯示路線摘要
- **WHEN** `currentRoute` 已設定
- **THEN** SHALL 顯示 `distanceKm`（公里、1 位小數）、`estimatedTimeMin`（分鐘，有明細時顯示至小數點後 2 位）、`speedCameras` 數量、`parkingSuggestions` 列表（名稱、空位數、距離）

#### Scenario: 所選路線的時間明細
- **WHEN** 選中路線有 `timeBreakdown`
- **THEN** 摘要 SHALL 分列行駛、途中號誌停等（節點數與每節點秒數）及 CCTV 加時，零值也顯示，30 秒 SHALL NOT 顯示為 1 分鐘
- **AND** SHALL NOT 重複加計任何時間或把原路線的加時移到建議路線；切換路線時同步切換明細

#### Scenario: 舊訊息相容
- **WHEN** 選中路線缺少 `timeBreakdown`
- **THEN** SHALL 保留原有預估總時間，不捏造行駛與號誌明細，僅在 `queueDelayMin > 0` 時另顯示已計入的延遲

#### Scenario: 多條路線切換
- **WHEN** API 回傳 `routes.length > 1`
- **THEN** SHALL 顯示分頁切換器（例如 "路線 1 / 2 / 3"）讓使用者切換顯示
- **AND** 預設選中第一條

## ADDED Requirements

### Requirement: CCTV 回堵詳情面板
使用者點選 CCTV marker 或回堵路段時，應用 SHALL 開啟回堵詳情面板，由 store 的 `selectedQueueCameraId` 從地圖目前顯示的攝影機找出詳情。面板與路線摘要均以最近一次路線查詢結果為準，不推定 Kafka 會即時更新瀏覽器。

#### Scenario: 開啟面板
- **WHEN** 使用者點選某個 CCTV marker 或加時路段
- **THEN** 面板 SHALL 顯示攝影機 `name`、有 `trafficLevel` 時顯示車流等級及該鏡頭的實際加時（同路段無貢獻時不重計），並區分消散狀態（`clear`「已消散」，舊訊息維持「通行正常」、`queued`「一個週期未消散」、`congested`「連續回堵」、`offline`「影像中斷」、`stale`「資料過期」）
- **AND** 只在 `snapshotUrl` 有值時 SHALL 以 `<img>` 載入，附上 URL 編碼後的 `?observedAt=<observedAt>` 以指定該輪判讀定格；無值或載入失敗 SHALL 顯示替代文字，SHALL NOT 去掉參數改抓最新畫面
- **AND** SHALL 依 `cycles` 實際筆數（0–2）列出綠燈開始時間、`queuedAtGreenStart`、`remainingAtGreenEnd`、是否消散；空陣列時不顯示舊資料

#### Scenario: 判讀畫面已被取代
- **WHEN** 路線查詢後鏡頭已判讀另一週期或換來源，原定格請求回 404
- **THEN** 面板 SHALL 保留原查詢的週期資料，顯示「該次判讀畫面已無法取得，請重新查詢路線」，SHALL NOT 顯示其他來源的畫面

#### Scenario: 顯示改道前後車程
- **WHEN** 面板開啟、`currentRoute.queueBaseline` 非 null
- **THEN** `rerouted` 為 true 時 SHALL 顯示原路線含 CCTV 的車程 X 與建議路線車程 Y，X 為 `queueBaseline.estimatedTimeMin`、Y 為 `routes[0].estimatedTimeMin`，有明細時皆顯示至 0.01 分鐘，舊訊息沿用整分鐘
- **AND** `rerouted` 為 false 時 SHALL 顯示未達改道門檻及原路線含 CCTV 的車程
- **AND** SHALL 附註「車程差僅供比較路線，不代表實際可節省的時間」

#### Scenario: 影像中斷或過期
- **WHEN** 面板中的攝影機 `state` 為 `offline` 或 `stale`
- **THEN** SHALL 顯示影像中斷或資料過期，且不計該鏡頭加時，仍計行駛與號誌停等；若同路段另有生效中的鏡頭，改為說明僅排除此攝影機，不宣稱整段沒有加成

#### Scenario: 關閉面板
- **WHEN** 使用者點關閉按鈕，或執行下列六個 store 動作：`setCurrentRoute`（含 `null`、一般回應與聊天 `anchorMarkers` 分支）、`setSelectedRouteIndex`、`setOriginMarker`、`setDestMarker`、`setOriginText`（文字改變）、`setDestText`（文字改變）
- **THEN** `selectedQueueCameraId` SHALL 在同一次狀態更新設為 `null`，面板 SHALL 關閉

#### Scenario: 地址文字沒有改變
- **WHEN** `setOriginText` 或 `setDestText` 收到與原值相同的文字
- **THEN** SHALL 維持原來的路線與 `selectedQueueCameraId`，不因輸入事件重複觸發而關閉面板

### Requirement: 正式環境辨識畫面代理
`frontend/nginx.conf` SHALL 只把 `GET /cctv/cameras/{camera_id}/snapshot.jpg` 轉送到 compose 網路中的 `cctv-service:8010` 並去掉 `/cctv` 前綴。上游位址 SHALL 以 `resolver 127.0.0.11` 搭配變數在請求時解析，讓 cctv-service 沒有啟動時 nginx 仍能啟動。

#### Scenario: 轉送辨識畫面
- **WHEN** 瀏覽器請求 `/cctv/cameras/<camera_id>/snapshot.jpg`
- **THEN** nginx SHALL 把請求轉到 cctv-service 的 `/cameras/<camera_id>/snapshot.jpg`，保留 `observedAt` 查詢參數

#### Scenario: cctv-service 未啟動
- **WHEN** compose 中沒有啟動 cctv-service
- **THEN** frontend 容器 SHALL 正常啟動，`/` 與 `/api/` SHALL 正常運作，只有合法的快照請求回 HTTP 502

### Requirement: 前端不代理攝影機控制指令
Vite 與 nginx SHALL 只允許符合完整快照路徑、含單一合法攝影機 ID 的 GET 請求通過 `/cctv/` 代理；其他 `/cctv/` 路徑或方法一律在前端回 404，不轉送上游，也不回 SPA 首頁。

#### Scenario: 前端拒絕控制與非快照請求
- **WHEN** 透過任一前端代理請求 `/cctv/cameras`、POST 到 `replay`、`stop`、`live-segment` 或對快照路徑使用非 GET 方法
- **THEN** 代理 SHALL 回 HTTP 404，cctv-service SHALL NOT 收到這些請求，攝影機狀態不變
