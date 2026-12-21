# vd-live-traffic Specification

## Purpose
定義如何定時取得台北市車輛偵測器（VD）的即時車速、寫入 TimescaleDB，並觸發路段權重重算。

## Requirements
### Requirement: 定時拉取 TDX 即時 VD
系統 SHALL 定時從 TDX Live VD API 拉取台北市車輛偵測器資料。原訂的 data.taipei `GetVDDATA.xml` 自 2024-11 起停止更新，因此不使用。

#### Scenario: 定時輪詢
- **WHEN** multiagent-service 啟動後
- **THEN** SHALL 每 `VD_REFRESH_SECONDS` 秒（預設 300）呼叫 `GET /api/basic/v2/Road/Traffic/Live/VD/City/Taipei?$format=JSON`，逾時 30 秒
- **AND** SHALL 以 `TDX_CLIENT_ID`、`TDX_CLIENT_SECRET` 取得 OAuth2 token，並快取至到期前 60 秒

#### Scenario: 拉取失敗不中斷
- **WHEN** 認證、連線、逾時或非 2xx 使拉取失敗
- **THEN** SHALL 記錄錯誤、保留既有讀數與權重，並在下一輪重試

### Requirement: VD JSON 解析
系統 SHALL 把 `VDLives[].LinkFlows[].Lanes[]` 攤平為每車道一筆讀數。

#### Scenario: 解析車道
- **WHEN** 收到有效的 VD JSON
- **THEN** 每筆讀數 SHALL 含 `DataCollectTime`、`VDID`、`LaneID`、車速、佔有率，以及各車種加總的流量
- **AND** 缺少 `VDID` 或 `DataCollectTime` 的偵測器 SHALL 略過

#### Scenario: 無資料標記
- **WHEN** 車速、佔有率或流量為負值（例如 `-99`）、空值或無法解析
- **THEN** SHALL 存為 NULL，不得當作 0

### Requirement: VD 讀數寫入 TimescaleDB
系統 SHALL 將讀數寫入 `vd_reading` hypertable，主鍵為 `(ts, vdid, lane_no)`，保留 30 天。

#### Scenario: 重複抓取同一批
- **WHEN** 同一採集時間的資料被抓取兩次
- **THEN** SHALL 忽略已存在的資料列，不拋例外，並回報實際新增筆數

#### Scenario: 同鍵車道合併
- **WHEN** 同一 VD 的不同方向回報相同 `LaneID`
- **THEN** SHALL 先合併為一筆：流量加總、車速依流量加權平均（無流量時取平均）、佔有率取平均，SHALL NOT 任由衝突規則丟棄其中一筆

### Requirement: VD 更新後重算權重
每次成功拉取後，系統 SHALL 依序寫入讀數、`rebuild()`、`apply_to_graph()`。

#### Scenario: 重算失敗
- **WHEN** `rebuild()` 拋出例外
- **THEN** SHALL NOT 套用權重，graph 維持上一輪的值，背景工作繼續下一輪

### Requirement: VD 靜態資料與路網一起發布
VD 站點座標與道路類別 SHALL 由 data-init 從 data.taipei `VD.xml` 取得，並與路網、轉向規則在同一筆交易發布；服務啟動時 SHALL NOT 自行抓取。

#### Scenario: 完整重建
- **WHEN** data-init 由 OSM 重建路網
- **THEN** SHALL 取得 VD 站點、配對道路類別後一起發布；來源沒有有效站點時 SHALL 失敗並保留現有資料

#### Scenario: 對正式路網單獨更新 VD
- **WHEN** 在已有汽車轉向規則的資料庫執行 `scripts/seed_vd_static.py`
- **THEN** SHALL 拒絕寫入並提示改跑 data-init

