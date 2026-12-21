## Purpose

定義 TimescaleDB 的健康檢查流程，以及 main-service 和 multiagent-service 的資料庫連線設定。首次啟動時的初始化範圍包括啟用 TimescaleDB 擴充功能，建立路網、測速照相機與路況歷史資料表。

## Requirements

### Requirement: TimescaleDB Docker 服務設定 health check
Docker Compose 中的 timescaledb 服務 SHALL 定義 health check，確保 PostgreSQL 完全就緒後才允許依賴服務啟動。

#### Scenario: Health check 成功
- **WHEN** timescaledb 容器啟動完成
- **THEN** health check SHALL 使用 `pg_isready` 指令驗證資料庫可接受連線

#### Scenario: 依賴服務等待 DB 就緒
- **WHEN** 其他服務依賴 timescaledb
- **THEN** SHALL 使用 `depends_on` 搭配 `condition: service_healthy` 確保 DB 就緒後才啟動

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

### Requirement: main-service TimescaleDB 連線設定
main-service SHALL 能透過 Spring Data JPA 連線至 TimescaleDB。

#### Scenario: application.yml datasource 設定
- **WHEN** 檢查 main-service 的 `application.yml`
- **THEN** SHALL 包含 `spring.datasource` 設定區段，指向 TimescaleDB 的 JDBC URL、帳號和密碼

#### Scenario: JPA 依賴存在
- **WHEN** 檢查 `build.gradle.kts`
- **THEN** SHALL 包含 `spring-boot-starter-data-jpa` 和 `org.postgresql:postgresql` 依賴

#### Scenario: Hibernate DDL 設定
- **WHEN** 檢查 `application.yml` 的 JPA 設定
- **THEN** `spring.jpa.hibernate.ddl-auto` SHALL 設為 `update`，`spring.jpa.properties.hibernate.dialect` SHALL 設為 PostgreSQL dialect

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

### Requirement: 建立 speed_camera 表
init-db SQL script SHALL 建立 `speed_camera` 表。

#### Scenario: speed_camera 表結構
- **WHEN** init-db SQL script 執行
- **THEN** SHALL 建立 `speed_camera` 表，包含欄位：`id`（SERIAL PRIMARY KEY）、`latitude`（DOUBLE PRECISION NOT NULL）、`longitude`（DOUBLE PRECISION NOT NULL）、`direction`（VARCHAR）、`speed_limit`（INTEGER NOT NULL）、`address`（VARCHAR）、`nearest_edge_id`（INTEGER, REFERENCES traffic_edge）
