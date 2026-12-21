## Why

原本圖僅保留道路方向，A* 不知道車輛如何進入路口；Demo 因此選到 OSM 標示禁左的忠孝東路四段往大安路一段，且起訖偏好高連通路口而非使用者指定道路。必須處理整份臺北路網，而非調高紅燈秒數或硬編幾個路口。

## What Changes

- **BREAKING**：正式汽車圖改以同一份 OSM 來源的 node/way/relation 身分及方向建置，連同可稽核、與圖綁定的轉向資料一併還原；舊 DB 與快照須經新版 data-init 更新，舊路段 ID 不保證穩定。缺失、失配或未分類的正式圖不得提供無限制路線。 正式圖優先於舊 TDX JSON seed／20 m 合併；不採用另一草案的 40 秒。**BREAKING**：淘汰舊 osm2pgsql 的 OSM_NUM_PROCESSES、OSM_CACHE_MB、OSM_SLIM、OSM_FLAT_NODES 調校；SKIP_MIN_NODES 不能單獨啟用舊圖。
- **BREAKING**：Compose 的 TimescaleDB HA 改用掛在實際 PGDATA 的 `timescale_pgdata`。舊容器可能是唯一資料副本，切換前須從運行中 DB 完整備份並試還原。自訂 BBOX、PBF_URL 須讓建圖與服務共用，無限制清單的來源不得發布。 **BREAKING**：舊 VD 獨立寫入工具不再接受已套用汽車圖 schema 的資料庫，須由 data-init 一併重配與發布。
- 對匯入範圍內每筆 restriction 判讀車種、例外、時段、禁止或限定動作、單節點與多路段 via；禁止一般汽車通行及僅供特定用途的通道、明示淨寬或尺寸不足的道路不得成為捷徑。保留逐筆結果，區分已套用、汽車不可達、其他車種、資料異常等。
- 所有 A* 呼叫保留有效轉向歷史，包括 top-K、擴大搜尋與扣除 CCTV 的對照路線。改用可行駛道路幾何與方向定位起訖，按實際路段長度計價。
- 沿用途中每個號誌節點 20 秒、既有 CCTV 分級與預設停用實拍加時，不用 Google 時間反推成本；不調整 REST/Kafka 欄位格式。

## Capabilities

### New Capabilities
- `car-turn-policy`：一般小客車的 OSM 通行、路口轉向編譯、時段及全圖覆蓋稽核。

### Modified Capabilities
- `road-network-import`：新增正式 OSM 汽車圖、規則與快照的一致性要求。
- `astar-routing`：搜尋須尊重進入方向與限制，並依實際道路投影定位起訖。

## Impact

涉及 `scripts/`、`infra/data-init/`、`infra/init-db/`、`infra/docker-compose.yml`、`backend/multiagent-service/` 、前端聊天地圖標記與重訪車列明細及驗收紀錄。會改變選路、ETA、快照內容及內部 DB 結構。僅承諾此版來源與範圍內可辨識的規則，無法保證未被測繪、剛變更或臨時的現場標誌。部署前備份整份 DB 並試還原，停止舊服務、更新資料再啟動；不操作使用者目前的資料卷。
