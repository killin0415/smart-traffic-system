# osm-road-network Specification

## Purpose
定義如何以 OpenStreetMap 建立台北市汽車路網，包括來源範圍、道路篩選、路段幾何、號誌標記與 VD 的道路類別對應。發布與快照流程見 `road-network-import`。

## Requirements
### Requirement: 台北市 OSM 來源與範圍
data-init SHALL 以 Geofabrik 的台灣 OSM 擷取檔建立路網，並裁切到台北市範圍。發布、快照與失敗處理依 `road-network-import`「可驗證的正式汽車圖」。

#### Scenario: 預設來源與範圍
- **WHEN** 未指定 `PBF_URL` 與 `BBOX`
- **THEN** SHALL 使用 `taiwan-latest.osm.pbf`，以 `121.45,24.96,121.67,25.21` 裁切，並保留跨越邊界的完整道路

#### Scenario: 自訂來源
- **WHEN** 指定 `PBF_URL`
- **THEN** SHALL 使用該來源各自的快取，SHALL NOT 沿用預設來源的檔案或快照

### Requirement: 汽車道路篩選
系統 SHALL 只保留一般小客車可以通行的道路。

#### Scenario: 道路類別白名單
- **WHEN** 處理 OSM way
- **THEN** SHALL 只保留 `motorway`、`trunk`、`primary`、`secondary`、`tertiary` 及其 `_link`，以及 `unclassified`、`residential`、`living_street`、`service`、`road`
- **AND** SHALL 排除私人車道、停車場通道等特殊 `service` 道路、公車專用道及禁止汽車的 access 標籤

#### Scenario: 方向
- **WHEN** 道路標示單行、反向單行、圓環或國道
- **THEN** SHALL 只建立合法方向；雙向道路 SHALL 為每個方向各建立一筆路段

### Requirement: 保留 OSM 節點身分與道路形狀
系統 SHALL 以 OSM node 身分連接道路，並保存完整折線。

#### Scenario: 路段內容
- **WHEN** 建立一筆 `traffic_edge`
- **THEN** SHALL 保存 OSM way ID、方向、路名、道路類別、折線與沿折線計算的長度（公里），折線兩端與節點座標一致

#### Scenario: 速限
- **WHEN** 道路沒有可解析的 `maxspeed`
- **THEN** SHALL 使用 `default_maxspeed(highway)` 的預設值

### Requirement: 路網資料表
DB schema SHALL 以 PostGIS 保存節點、路段幾何與號誌標記。

#### Scenario: traffic_edge 欄位
- **WHEN** 檢查 `traffic_edge`
- **THEN** SHALL 含 `road_class`、`max_speed_kmh`、`oneway`、`geom geometry(LineString, 4326)`，並有 `geom` 的 GIST 索引與 `road_class` 索引
- **AND** SHALL NOT 含 `base_weight` 與 `tdx_section_id`

#### Scenario: traffic_node 欄位
- **WHEN** 檢查 `traffic_node`
- **THEN** SHALL 含 `geom geometry(Point, 4326)` 與 `has_signal BOOLEAN NOT NULL DEFAULT FALSE`，並有 `geom` 的 GIST 索引

### Requirement: 號誌對應到節點
系統 SHALL 在建圖時把 OSM `highway=traffic_signals` 對應到 30 公尺內的節點。

#### Scenario: 標記號誌節點
- **WHEN** 節點 30 公尺內有至少一個號誌點
- **THEN** SHALL 設 `has_signal = TRUE`；多個號誌點對應同一節點時仍只算一個號誌節點

#### Scenario: 附近沒有節點
- **WHEN** 號誌點 30 公尺內沒有節點
- **THEN** SHALL 忽略該號誌點，不影響建圖

### Requirement: VD 對應道路類別
系統 SHALL 在建圖時把每個 VD 對應到最近路段的道路類別，寫入 `vd_static.snapped_road_class`。

#### Scenario: 100 公尺內有路段
- **WHEN** VD 100 公尺內有路段
- **THEN** SHALL 寫入最近路段的 `road_class`

#### Scenario: 100 公尺內沒有路段
- **WHEN** VD 100 公尺內沒有路段
- **THEN** `snapped_road_class` SHALL 為 NULL，該 VD 不計入同類道路平均

### Requirement: 資料庫映像同時支援 PostGIS 與 TimescaleDB
資料庫 SHALL 使用同時支援兩個 extension 的 PostgreSQL 14 映像。

#### Scenario: 映像與 extension
- **WHEN** 檢查 `infra/docker-compose.yml` 並首次啟動資料庫
- **THEN** 映像 SHALL 為 `timescale/timescaledb-ha:pg14-all` 或同等映像，且 SHALL 啟用 `timescaledb`、`postgis` 與 `postgis_topology`

