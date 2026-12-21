## Purpose

Defines the service naming, directory structure, and entry point requirements for the backend services.
## Requirements
### Requirement: 服務重新命名為 multiagent-service
Python AI 服務在所有目錄路徑、Docker/compose 服務名稱、log 前綴及文件中 SHALL 命名為 `multiagent-service`。

#### Scenario: 目錄結構
- **WHEN** 列出 `backend/` 目錄
- **THEN** SHALL 包含 `multiagent-service/`，且 SHALL NOT 包含 `agent-service/`

#### Scenario: Docker compose 服務名稱
- **WHEN** 檢查 `infra/docker-compose.yml`
- **THEN** 服務名稱 SHALL 為 `multiagent-service`（若該服務有定義）

#### Scenario: 應用程式中繼資料
- **WHEN** multiagent-service 啟動
- **THEN** FastAPI app title 和 health check 回應 SHALL 引用 `multiagent-service`

### Requirement: multiagent-service 進入點不含 gRPC
multiagent-service 的主要進入點 SHALL 只啟動 FastAPI（HTTP）和 Kafka consumer — 不包含 gRPC server。

#### Scenario: 服務啟動元件
- **WHEN** multiagent-service 透過 `main.py` 啟動
- **THEN** SHALL 啟動 FastAPI HTTP server 和 Kafka consumer 背景任務，且 SHALL NOT 啟動 gRPC server

#### Scenario: Kafka consumer 訂閱的 topic
- **WHEN** multiagent-service 的 Kafka consumer 啟動
- **THEN** SHALL 訂閱由環境變數 `KAFKA_SUBSCRIBE_TOPICS` 指定的 topic 集合（comma-separated 字串）
- **AND** 當 `KAFKA_SUBSCRIBE_TOPICS` 未設定、為空字串、或全為空白時 SHALL 使用預設值 `chat.request,route.request,geocode.request`（涵蓋 chat agent、route planning 與地址查詢的入口，與程式中的 `DEFAULT_SUBSCRIBE_TOPICS` 一致）
- **AND** SHALL NOT 預設訂閱 `traffic.metrics`（系統不再從外部 YOLO 節點吃擁塞訊號，graph 的基礎權重由 TDX live polling 提供，路口回堵加成另由 `queue.event` 提供）；若要重新啟用 `traffic.metrics`，須另行註冊對應 handler 並在環境變數加入訂閱
- **AND** 程式預設值 SHALL NOT 包含 `queue.event`；需要回堵加成的部署（`infra/docker-compose.yml`）SHALL 在 `KAFKA_SUBSCRIBE_TOPICS` 明確加入 `queue.event`

### Requirement: main-service 不含 gRPC client
main-service SHALL 完全透過 Kafka 與 multiagent-service 通訊。SHALL NOT 存在 gRPC channel 或 stub 設定。

#### Scenario: 無 gRPC 設定類別
- **WHEN** 檢查 main-service 的 Spring 設定
- **THEN** SHALL 不存在 `GrpcClientConfig` 或 `ManagedChannel` bean

#### Scenario: application config 不含 gRPC
- **WHEN** 檢查 `application.yml`
- **THEN** SHALL 不存在 `grpc` 設定區段

#### Scenario: ChatController 使用 Kafka
- **WHEN** `ChatController` 處理 POST `/api/v1/chat/message`
- **THEN** SHALL 向 Kafka `chat.request` topic 發送訊息並從 `chat.response` topic 消費，而非呼叫任何 gRPC stub

### Requirement: cctv-service 服務結構
路口影像分析服務 SHALL 位於 `backend/cctv-service/`，以 `uv` 管理 Python 環境（`pyproject.toml` 與 `uv.lock` 在同目錄），以 FastAPI 提供 HTTP 端點，預設 port 8010。CPU 版 PyTorch SHALL 透過 `pyproject.toml` 中 `explicit = true` 的 `[[tool.uv.index]]` 與 `[tool.uv.sources]` 取得，由 `uv` 鎖定及安裝相依套件。`infra/docker-compose.yml` SHALL 定義名為 `cctv-service` 的服務，加入 `traffic-net` 網路，僅將控制埠發佈到 `127.0.0.1:8010:8010`，掛載 repo 根目錄的 `data/cctv/clips` 為唯讀的 `CCTV_CLIPS_DIR`，並設定 `KAFKA_BOOTSTRAP_SERVERS`。

#### Scenario: 目錄結構
- **WHEN** 列出 `backend/` 目錄
- **THEN** SHALL 包含 `cctv-service/`，其中 SHALL 有 `pyproject.toml`、`uv.lock`、`main.py`、`src/`、`scripts/`、`config/`、`dataset/`、`models/`、`reports/`、`tests/`

#### Scenario: 執行方式
- **WHEN** 在 `backend/cctv-service/` 執行服務、腳本或測試
- **THEN** SHALL 使用 `uv run ...`（例如 `uv run python main.py`、`uv run pytest`），文件與腳本 SHALL NOT 直接呼叫虛擬環境內的 Python 解譯器

#### Scenario: PyTorch 為 CPU 版
- **WHEN** 檢查 `backend/cctv-service/uv.lock`
- **THEN** `torch` 與 `torchvision` SHALL 解析自 `https://download.pytorch.org/whl/cpu`，其他套件 SHALL 解析自預設 index

#### Scenario: compose 服務
- **WHEN** 檢查 `infra/docker-compose.yml`
- **THEN** SHALL 存在 `cctv-service` 服務，`kafka-init` 建立的 topic 清單 SHALL 包含 `queue.event`，`multiagent-service` 的 `KAFKA_SUBSCRIBE_TOPICS` SHALL 包含 `queue.event`
- **AND** `frontend` 與 `multiagent-service` SHALL NOT `depends_on` cctv-service，停掉 cctv-service 不影響其他服務啟動
- **AND** 主機埠 SHALL 僅綁定 `127.0.0.1:8010`，SHALL NOT 隨 `FRONTEND_BIND` 開放到其他介面

