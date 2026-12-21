## REMOVED Requirements

### Requirement: TDX OAuth2 認證
**Reason**: 整個 TDX-based 路網匯入流程被 `osm-road-network` capability 取代。OSM PBF 是公開資料，不需要 OAuth。

**Migration**: 路網改由 data-init 從 OSM 建立，不再呼叫 TDX API。`TDX_CLIENT_ID` / `TDX_CLIENT_SECRET` 仍為即時 VD 所需，見 `vd-live-traffic`。

### Requirement: TDX Section API 資料抓取
**Reason**: TDX Section API 對台北覆蓋差（4×4 km bbox 只有 81 條路段，巷弄全缺），且 SpeedLimit 欄位缺失需用 RoadClass 推估。被 OSM 取代後路網規模從 81 → 80k+ edges。

**Migration**: 不再呼叫 TDX `Section/City/Taipei` endpoint。改由 data-init 從 Geofabrik 下載 PBF。

### Requirement: TDX SectionShape API 幾何線抓取
**Reason**: OSM way 自帶完整 geometry（不只起終點），不再需要從 SectionShape API 補幾何。

**Migration**: 不再呼叫 TDX `SectionShape/City/Taipei`。OSM way 的形狀由 data-init 直接寫入 `traffic_edge.geom`。

### Requirement: 速限推估
**Reason**: OSM way 含原生 `maxspeed` tag（雖非全覆蓋）。沒 `maxspeed` 的 way 由 `default_maxspeed(highway)` PL/pgSQL function 套法規預設值（`osm-road-network` capability 規範）。RoadClass 0~6 對應表不再使用。

**Migration**: 移除 Python `_infer_speed_limit(road_class)` function。改用 SQL `default_maxspeed(highway)` function。

### Requirement: 路網 JSON 快照產出
**Reason**: 路網直接存入 PostGIS 的 `traffic_node` / `traffic_edge`，不再使用 JSON。

**Migration**: `data/taipei_road_sections.json` 已刪除。repo 內改附 data-init 使用的 PostgreSQL 快照。

### Requirement: Node 推導與座標去重
**Reason**: 改以 OSM node 身分連接道路，不再依距離合併座標。

**Migration**: 移除 Python `deduplicate_nodes(candidates, tolerance_m=20)` 函式。`Coord` / `ParsedNode` dataclass 隨 `road_network.py` 一併移除。

### Requirement: Edge 建立與 base_weight 計算
**Reason**: edge `base_weight` 欄位移除，由 `WeightProvider` 動態計算。Edge 改由 `src/road_rules` 從 OSM 建立。

**Migration**: 移除 Python `compute_base_weight(length_km, speed_limit_kmh)` 函式。`traffic_edge.base_weight` 欄位 DROP COLUMN。

### Requirement: 啟動時自動 seed 路網資料
**Reason**: 路網、轉向規則與 VD 站點由 data-init 在服務啟動前一起發布，lifespan 不再匯入路網；缺少路網時中止啟動。

**Migration**:
1. 移除 `seed_road_network()` 函式
2. Compose 讓 multiagent-service 等 data-init 成功結束後才啟動
3. 路網為空時服務中止啟動並提示執行 data-init

### Requirement: 路網匯入 unit test
**Reason**: 原本驗 JSON 解析、Haversine 去重、Python base_weight 計算的測試已不適用。改測 OSM 建圖、轉向規則與發布流程。

**Migration**: 移除 `tests/test_road_network.py`，由 `tests/` 下的建圖、轉向與快照測試取代。

### Requirement: 路網解析保留 TDX Section ID
**Reason**: OSM way 沒有 TDX SectionID 概念。`traffic_edge.tdx_section_id` 欄位移除。VD 對應 edge 改用 PostGIS 空間 snap（`vd-live-traffic` capability）。

**Migration**:
1. `traffic_edge.tdx_section_id` 欄位 DROP COLUMN
2. `ParsedEdge.tdx_section_id` field 移除（連 `ParsedEdge` 類別本身一併移除）

### Requirement: Seed 時寫入 tdx_section_id
**Reason**: `tdx_section_id` 欄位移除，連帶此 seed 寫入需求消失。

**Migration**: 對應 ORM 寫入邏輯移除。
