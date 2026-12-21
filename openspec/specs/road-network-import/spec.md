## Purpose

定義從 TDX Section / SectionShape API 抓取台北市路網資料、過濾 bounding box、推導 traffic node、計算 edge base_weight、產出 JSON 快照，並在 multiagent-service 啟動時自動 seed 進 DB 的需求規範。正式環境優先使用 data-init 從同版 OSM 產生、與轉向規則綁定的有向汽車圖，見「可驗證的正式汽車圖」。
## Requirements
### Requirement: TDX OAuth2 認證
TDX 抓取 script SHALL 使用 OAuth2 Client Credentials 向 TDX 認證端點取得 access token。

#### Scenario: 成功取得 token
- **WHEN** 提供有效的 `TDX_CLIENT_ID`（或 `TDX-CLIENT-ID`）和 `TDX_CLIENT_SECRET`（或 `TDX-CLIENT-SECRET`）環境變數，或專案根目錄存在 `.env` 檔案
- **THEN** script SHALL 向 TDX OAuth2 端點發送 POST 請求，取得 access token

#### Scenario: 認證失敗
- **WHEN** `TDX_CLIENT_ID` 或 `TDX_CLIENT_SECRET` 無效或未設定
- **THEN** script SHALL 輸出明確錯誤訊息並以非零 exit code 結束

### Requirement: TDX Section API 資料抓取
script SHALL 從 TDX Section API (`/api/basic/v2/Road/Traffic/Section/City/Taipei`) 抓取 **Taipei** 路段資料。

> **注意**：原定使用 `Basic/RoadSection` API 已返回 404（2026-04-06），改用 Section API。本次（2026-05-05）從 Kaohsiung 切換到 Taipei，因為 `Live/City/Kaohsiung` 不支援、VD 路徑資料品質不可用。

#### Scenario: 成功抓取路段資料
- **WHEN** 使用有效 access token 呼叫 Section API
- **THEN** script SHALL 取得 Taipei 所有路段資料，包含 SectionID、路名、路長、起終點座標、RoadClass

#### Scenario: Bounding box 過濾
- **WHEN** 取得全部路段資料後
- **THEN** script SHALL 在 Python 端過濾，僅保留至少一端座標落在 bounding box 內的路段
- **AND** bounding box SHALL 以台北車站 (25.0478, 121.5170) 為中心、半徑約 2.2km，西南角 (25.0278, 121.4970)、東北角 (25.0678, 121.5370)

#### Scenario: API 回傳分頁資料
- **WHEN** Section API 回傳的資料超過單次上限
- **THEN** script SHALL 處理分頁（$top + $skip），確保取得完整資料集

#### Scenario: API Rate Limit
- **WHEN** TDX API 回傳 HTTP 429 Too Many Requests
- **THEN** script SHALL 等待後重試，而非直接失敗

#### Scenario: API 呼叫失敗
- **WHEN** TDX API 回傳其他 HTTP 錯誤（如 401、500）
- **THEN** script SHALL 輸出錯誤訊息，包含 HTTP status code 和回應內容，並以非零 exit code 結束

### Requirement: TDX SectionShape API 幾何線抓取
script SHALL 從 TDX SectionShape API (`/api/basic/v2/Road/Traffic/SectionShape/City/Taipei`) 抓取路段完整幾何線。

#### Scenario: 成功抓取幾何資料
- **WHEN** 使用有效 access token 呼叫 SectionShape API
- **THEN** script SHALL 取得每筆路段的 WKT LINESTRING 幾何資料

#### Scenario: 幾何與路段 ID 對應
- **WHEN** 將 SectionShape 資料與 Section 資料合併
- **THEN** SHALL 透過 SectionID 對應，將 WKT Geometry 附加到對應的路段記錄中

### Requirement: 速限推估
Section API 不提供速限欄位，script SHALL 從 RoadClass 推估速限。

#### Scenario: RoadClass 速限對應
- **WHEN** 一筆路段的 RoadClass 為已知值（0~6）
- **THEN** SHALL 依下表推估速限：0→110, 1→70, 2→80, 3→70, 4→60, 5→50, 6→50 km/h

#### Scenario: 未知 RoadClass
- **WHEN** 一筆路段的 RoadClass 不在 0~6 範圍
- **THEN** SHALL 使用預設速限 40 km/h

### Requirement: 路網 JSON 快照產出
script SHALL 將抓取結果儲存為結構化 JSON 檔案。

#### Scenario: 成功產出 JSON 檔案
- **WHEN** TDX 資料抓取完成
- **THEN** script SHALL 將資料寫入 `data/taipei_road_sections.json`，每筆路段包含 `RoadSectionID`、`RoadName`、`geometry`（起終點座標陣列）、`RoadLength`（公尺）、`SpeedLimit`（推估值）
- **AND** 若有對應的 SectionShape，SHALL 包含 `geometry_wkt` 欄位（WKT LINESTRING）

#### Scenario: JSON 檔案格式
- **WHEN** 檢查產出的 JSON 檔案
- **THEN** SHALL 為合法 JSON，使用 UTF-8 編碼，包含 `metadata`（抓取時間、bounding box、city=Taipei、資料來源）和 `road_sections` 陣列

### Requirement: Node 推導與座標去重
seed 邏輯 SHALL 從路段座標推導 traffic node，並對相近座標進行去重。

#### Scenario: 從路段端點推導 node
- **WHEN** 解析一筆路段的 geometry
- **THEN** SHALL 取出路段的起點和終點座標作為候選 node

#### Scenario: Snap tolerance 去重
- **WHEN** 兩個候選 node 的 Haversine 距離小於 20 公尺
- **THEN** SHALL 視為同一 node，合併為一筆（取其中一個座標）

#### Scenario: 距離超過 tolerance 的 node 保持獨立
- **WHEN** 兩個候選 node 的 Haversine 距離大於等於 20 公尺
- **THEN** SHALL 視為不同 node，各自建立獨立紀錄

### Requirement: Edge 建立與 base_weight 計算
seed 邏輯 SHALL 從每筆路段建立 traffic edge，並計算 base_weight。

#### Scenario: 從路段建立 edge
- **WHEN** 解析一筆路段
- **THEN** SHALL 建立一條 edge，連接該路段起點和終點對應的 node

#### Scenario: base_weight 計算
- **WHEN** 一筆路段長度為 L km、速限為 S km/h
- **THEN** edge 的 `base_weight` SHALL 為 `L / S`（單位：小時）

#### Scenario: 速限為零或缺失
- **WHEN** 一筆路段的速限為 0 或未提供
- **THEN** SHALL 使用預設速限 40 km/h 計算 base_weight

### Requirement: 啟動時自動 seed 路網資料
multiagent-service 啟動時 SHALL 自動偵測 DB 是否需要 seed，並從 JSON 快照匯入路網資料。

#### Scenario: DB 為空時自動 seed
- **WHEN** multiagent-service 啟動且 `traffic_node` 表為空
- **THEN** SHALL 從 `data/taipei_road_sections.json` 讀取資料，執行 node 推導、去重、edge 建立，並寫入 DB

#### Scenario: DB 已有資料時跳過 seed
- **WHEN** multiagent-service 啟動且 `traffic_node` 表已有資料
- **THEN** SHALL 跳過 seed 流程，不做任何寫入

#### Scenario: JSON 檔案不存在
- **WHEN** multiagent-service 啟動但 `data/taipei_road_sections.json` 不存在
- **THEN** SHALL 記錄警告 log 並繼續啟動，不中斷服務

### Requirement: 路網匯入 unit test
路網匯入相關邏輯 SHALL 有完整的 unit test 覆蓋。

#### Scenario: JSON 解析 test
- **WHEN** 執行 unit test
- **THEN** SHALL 驗證 JSON 檔案能正確解析為路段物件列表

#### Scenario: Node 去重 test
- **WHEN** 執行 unit test，輸入包含距離小於 20m 的重複座標
- **THEN** SHALL 驗證去重後 node 數量正確減少

#### Scenario: base_weight 計算 test
- **WHEN** 執行 unit test，輸入已知長度和速限
- **THEN** SHALL 驗證 base_weight 計算結果正確

#### Scenario: CI workflow 整合
- **WHEN** GitHub Actions CI pipeline 執行
- **THEN** SHALL 包含路網匯入相關 test，且 test 失敗時 pipeline SHALL 失敗

### Requirement: 路網解析保留 TDX Section ID
`road_network.py` 的 `ParsedEdge` dataclass 及解析邏輯 SHALL 保留 TDX 的 `RoadSectionID`。

#### Scenario: ParsedEdge 包含 tdx_section_id
- **WHEN** 檢查 `ParsedEdge` dataclass
- **THEN** SHALL 包含 `tdx_section_id: str` 欄位

#### Scenario: 解析時提取 RoadSectionID
- **WHEN** `parse_road_network()` 處理一筆 road section
- **THEN** SHALL 從 section dict 的 `RoadSectionID` 欄位提取值，寫入 `ParsedEdge.tdx_section_id`

### Requirement: Seed 時寫入 tdx_section_id
`seed.py` 的 seed 邏輯 SHALL 將 `ParsedEdge.tdx_section_id` 寫入 `TrafficEdge.tdx_section_id`。

#### Scenario: seed 路網時包含 tdx_section_id
- **WHEN** `seed_road_network()` 建立 TrafficEdge ORM 物件
- **THEN** SHALL 從對應的 ParsedEdge 取得 `tdx_section_id` 並設定到 TrafficEdge

### Requirement: 可驗證的正式汽車圖
正式 data-init SHALL 從同版 OSM 產生有向汽車圖與可稽核 restriction 資料，保留道路曲線與節點身分，並將圖與規則綁定。 此入口優先於既有 TDX JSON 與 20 m 去重流程。

#### Scenario: 同位置而不同路口
- **WHEN** 不同 OSM node 在相同座標或相近格點，或轉向節點位於長路中
- **THEN** SHALL 不憑距離建立連接，亦不得因形狀點收縮遺失必須檢查的轉向

#### Scenario: 全量、快照及既有資料卷
- **WHEN** 正式啟動使用完整重建、已匯出的快照或既有資料卷
- **THEN** SHALL 確認圖、配方與規則相符才重用，舊圖必須更新，匯出與還原均須包括規則；更新時同步處理路段關聯資料。同一來源與規則版本才可重用；失敗不得清空現有圖、VD 或相機，成功須保留相機原始紀錄並重配。

#### Scenario: 規則破損
- **WHEN** 非空正式圖缺少 policy、來源核帳無效、規則引用不存在或不連續的路段、或資料指紋不符
- **THEN** SHALL 明確拒絕使用，不得退回無禁令的規劃

#### Scenario: 升級切換資料卷與設定
- **WHEN** 由舊 TimescaleDB HA 容器遷移或以自訂來源與範圍啟動
- **THEN** Compose SHALL 使用實際 PGDATA 掛點，提示先從原容器備份並驗證還原；建圖與路由 SHALL 共用相同來源與區域，拒絕空清單、編譯器不符或配對後 VD 內容不符的發布

#### Scenario: 完整發布取得新版 VD
- **WHEN** 同一來源與配方的完整發布取得不同站數且已核對配對及圖指紋
- **THEN** 重啟 SHALL 保留該有效發布，不因舊快照站數不同而覆蓋；不能用舊 VD CLI 修改正式圖，快照實際還原時仍核對其自身筆數

