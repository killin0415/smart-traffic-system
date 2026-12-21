## MODIFIED Requirements

### Requirement: TimescaleDB extension 自動初始化
TimescaleDB 容器首次啟動時 SHALL 自動啟用 `timescaledb`、`postgis` 與 `postgis_topology`，並建立路網、VD、停車場與測速照相機資料表。

#### Scenario: 首次啟動執行 init script
- **WHEN** timescaledb 容器首次啟動（無既有資料）
- **THEN** SHALL 依序執行 `infra/init-db/` 目錄下的 SQL script

#### Scenario: 建立 traffic_node 表
- **WHEN** init-db SQL script 執行
- **THEN** SHALL 建立 `traffic_node` 表，包含 `id`、`latitude`、`longitude`、`geom` 與 `has_signal`

#### Scenario: 建立 traffic_edge 表
- **WHEN** init-db SQL script 執行
- **THEN** SHALL 建立 `traffic_edge` 表，包含 `id`、`source_node_id`、`target_node_id`（REFERENCES traffic_node）、`road_name`、`length_km`、`road_class`、`max_speed_kmh`、`oneway` 與 `geom`

#### Scenario: 重複啟動不重複執行
- **WHEN** timescaledb 容器重新啟動（已有資料）
- **THEN** init script SHALL NOT 重複執行（PostgreSQL entrypoint 預設行為）

#### Scenario: 可重複套用
- **WHEN** 對已初始化的資料庫再次執行 init SQL
- **THEN** SHALL 不報錯，也不清除既有資料

### Requirement: multiagent-service TimescaleDB 連線設定
multiagent-service SHALL 能透過 SQLAlchemy + asyncpg 連線至 TimescaleDB。

#### Scenario: 資料庫連線設定模組
- **WHEN** multiagent-service 啟動
- **THEN** SHALL 從環境變數讀取 `DATABASE_URL`，並使用 SQLAlchemy async engine 建立連線

#### Scenario: 資料庫重新啟動
- **WHEN** 資料庫重新啟動，連線池內仍有失效連線
- **THEN** SHALL 在使用前檢查並更換失效連線，資料庫恢復後的第一個請求 SHALL 正常完成

#### Scenario: 預設連線字串
- **WHEN** `DATABASE_URL` 環境變數未設定
- **THEN** SHALL 使用預設值 `postgresql+asyncpg://admin:secret@localhost:5432/traffic_data`

## REMOVED Requirements

### Requirement: 建立 traffic_history hypertable
**Reason**: 路段車速歷史改由 `vd_reading` 保存，見 `vd-live-traffic`。

**Migration**: 移除 `traffic_history` 表，查詢改用 `vd_reading`。
