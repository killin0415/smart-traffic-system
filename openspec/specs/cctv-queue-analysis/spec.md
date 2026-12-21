# cctv-queue-analysis Specification

## Purpose

定義 cctv-service 如何從影像辨識車輛、追蹤綠燈開始時的原車列、依號誌相位計算每個週期是否消散與連續未消散次數，並發布 `queue.event`。也包含去識別化辨識畫面與本機控制 API。

## Requirements
### Requirement: 車輛辨識
cctv-service SHALL 以 Ultralytics YOLO（權重由 `YOLO_WEIGHTS` 指定，預設 `yolo26n.pt`）辨識影格中的 COCO 類別 `person`(0)、`car`(2)、`motorcycle`(3)、`bus`(5)、`truck`(7)，信心值門檻 0.3。只有車輛類別 SHALL 送進追蹤器；`person` 只用於去識別化。辨識與追蹤 SHALL 以 `CCTV_PROCESS_FPS`（預設 5）抽幀執行。

#### Scenario: 車輛送入追蹤器
- **WHEN** 一個處理影格中辨識出 2 台 `car`、1 台 `motorcycle` 與 1 個 `person`
- **THEN** 追蹤器 SHALL 收到 3 筆偵測（格式為 `([left, top, w, h], confidence, class_name)`），`person` SHALL NOT 送入

#### Scenario: 依處理 FPS 抽幀
- **WHEN** 來源為 30 fps 且 `CCTV_PROCESS_FPS=5`
- **THEN** 每秒 SHALL 約執行 5 次辨識與追蹤（每 6 幀一次）

### Requirement: 原車列追蹤與週期指標
cctv-service SHALL 以 Deep SORT（`deep-sort-realtime`，`embedder="mobilenet"`）追蹤車輛，以 bounding box 底邊中點為參考點，並對每個號誌週期計算：
- `queued_at_green_start`：綠燈開始那一個處理影格中，已確認、參考點在 `lane_polygon` 內且位於停止線上游側的追蹤 ID 數（即「原車列」）。
- `crossed_during_green`：原車列中，在綠燈開始到結束之間參考點由上游側變到下游側的 ID 數。
- `remaining_at_green_end`：綠燈結束時，原車列中尚未通過停止線的 ID 數；已失去追蹤的 ID 以最後位置判斷，仍在上游側即計入。
- `remaining_ratio`：`remaining_at_green_end / queued_at_green_start`；`queued_at_green_start = 0` 時為 0。

每段片段（含循環換段）及每次即時擷取開始時，SHALL 重建追蹤器並從首幀起暖機 `WARMUP_S = 1` 秒。暖機期間 SHALL 照常辨識及追蹤，但綠燈開始早於第 1 秒、起訖不完整或不在同一段內的週期 SHALL NOT 判讀、發布或當成空車列。

#### Scenario: 綠燈期間才抵達的車不計入
- **WHEN** 綠燈開始時原車列有 ID {1, 2, 3}，綠燈期間 ID 4 進入車道多邊形但綠燈結束時未通過
- **THEN** `queued_at_green_start` SHALL 為 3，`remaining_at_green_end` SHALL NOT 包含 ID 4

#### Scenario: 通過停止線
- **WHEN** 原車列 {1, 2, 3} 中 ID 1、2 在綠燈期間通過停止線，ID 3 綠燈結束時仍在上游側
- **THEN** `crossed_during_green` SHALL 為 2、`remaining_at_green_end` SHALL 為 1、`remaining_ratio` SHALL 約為 0.333

#### Scenario: 失去追蹤的車
- **WHEN** 原車列中 ID 2 在綠燈期間失去追蹤，最後位置在上游側
- **THEN** ID 2 SHALL 計入 `remaining_at_green_end`

#### Scenario: 沒有排隊車
- **WHEN** 暖機後開始的完整綠燈，起始處理影格內沒有符合條件的已確認追蹤 ID
- **THEN** `queued_at_green_start` 與 `remaining_at_green_end` SHALL 為 0、`remaining_ratio` SHALL 為 0

#### Scenario: 不完整的週期
- **WHEN** 片段開頭時已是綠燈，或綠燈尚未結束片段就結束
- **THEN** 該週期 SHALL NOT 判讀、SHALL NOT 改變狀態機、SHALL NOT 發布事件

#### Scenario: 暖機邊界
- **WHEN** 兩段片段分別在首幀後 0.8 秒及 1.0 秒開始完整綠燈
- **THEN** 第一段該輪 SHALL 略過且不發布，第二段該輪 SHALL 正常計算；相同規則適用於重播、即時、訓練與評估

### Requirement: 號誌相位來源
重播 SHALL 只以 `backend/cctv-service/dataset/labels.csv` 內該攝影機與片段的綠燈起訖判斷相位，SHALL NOT 使用 `signal_roi`。即時擷取 SHALL 只以 `signal_roi` 的綠色像素比例判斷；每一狀態持續 1 秒才確認。首個穩定狀態只作初始化，須先確認非綠，再確認轉綠才算綠燈開始。切換時刻、車列與計數 SHALL 回溯到穩定區段第一個處理影格。

#### Scenario: 重播片段有標註
- **WHEN** 重播的 `session_id` 在 `labels.csv` 中有週期標註
- **THEN** 週期邊界 SHALL 取自標註的 `green_start_s` 與 `green_end_s`（相對於片段開頭的秒數）

#### Scenario: 已檢視但無可用週期的片段
- **WHEN** 有效播放清單中某段 sidecar 標明 `no_valid_cycle: true` 且該段無標註列
- **THEN** 該段 SHALL 正常播放及更新去識別化畫面，但 SHALL NOT 產生週期、改用 ROI 或發布空車列事件

#### Scenario: 即時擷取從綠燈中途開始
- **WHEN** 來源首幀起連續 3 秒皆綠，之後穩定非綠，再於第 8 秒轉綠並持續超過 1 秒
- **THEN** 初始綠燈 SHALL NOT 算一輪；下一輪 SHALL 於第 9 秒確認，但起點及原車列取第 8 秒的影格

#### Scenario: 號誌燈閃動
- **WHEN** `signal_roi` 的判斷結果在綠／非綠之間切換、但每次持續不到 1 秒
- **THEN** SHALL NOT 產生新的綠燈開始或結束事件

#### Scenario: 沒有可用的相位來源
- **WHEN** 重播有未標註且未標 `no_valid_cycle: true` 的片段，整份清單無可判讀週期，或要求即時擷取但未設 `signal_roi`
- **THEN** SHALL 拒絕（API 回 409，訊息說明原因；重播列出相關 `session_id`），目前來源維持不變

### Requirement: 回堵判讀
cctv-service SHALL 載入 `backend/cctv-service/models/queue_tree.joblib` 的決策樹，以 `[remaining_ratio, crossed_during_green]` 判斷每個週期是否未消散（`uncleared`）。`queued_at_green_start = 0` 的週期 SHALL 直接判定為已消散，不經模型。

#### Scenario: 一般週期
- **WHEN** 一個完整週期結束且 `queued_at_green_start > 0`
- **THEN** SHALL 以決策樹輸出該週期的 `uncleared`

#### Scenario: 模型檔不存在
- **WHEN** 啟動時找不到模型檔
- **THEN** 服務 SHALL 仍啟動，`GET /health` SHALL 回 `model_loaded: false`，所有攝影機 SHALL 保持 idle（即使 `CCTV_MODE=replay` 也不自動重播），重播與即時擷取 API SHALL 回 503

### Requirement: 啟動時自動重播
`CCTV_MODE=replay`（預設）且模型已載入時，`replay_clips` 非空且通過 `cctv-video-source` 整份清單預檢的攝影機 SHALL 在啟動後開始循環重播。預檢不符的攝影機 SHALL 記 WARNING（含 `camera_id` 與原因）並保持 idle。`CCTV_MODE=idle` 時所有攝影機 SHALL 等待 API 指令。idle 的攝影機 SHALL NOT 發布事件。

#### Scenario: 條件齊全
- **WHEN** 模型已載入、`CCTV_MODE=replay`，某攝影機的 `replay_clips` 通過完整預檢
- **THEN** 該攝影機 SHALL 開始重播，`GET /cameras` 中的 `source` SHALL 為 `replay`

#### Scenario: 片段缺標註
- **WHEN** 某攝影機的 `replay_clips` 有一段沒有標註也沒有 `no_valid_cycle: true`
- **THEN** 該攝影機 SHALL 保持 idle，SHALL 記 WARNING，服務其他攝影機 SHALL 不受影響

### Requirement: 連續未消散狀態機
cctv-service SHALL 為每支攝影機維護 `t_prev`（前一個已判讀綠燈的起始 `media_time`）、有效週期設定 `C`、`consecutive_uncleared` 與 `cycles`。只有同一來源、同一輪播放、有效 `C` 未變，且本次綠燈起始影片時間與 `t_prev` 的差 `Δ` 滿足 **`0.75C < Δ ≤ 1.5C`**，才判為連續、事件 `cycle_length_s = Δ`。否則 SHALL 在計入本輪前清空連續數、`cycles` 和前值，事件 `cycle_length_s = null`。換段可以延續符合條件的週期，不能延續追蹤 ID；清單循環、切換來源或變更 `C` 時 SHALL 明確重置，不靠播放速度或僅靠時間倒退。

判讀後 SHALL 更新 `t_prev`。消散時連續數歸零，狀態為 `clear`；未消散時連續數加 1，等於 1 為 `queued`、至少 2 為 `congested`。`clear`、`queued` 的 `cycles` 只含本週期；`congested` 僅含最近兩個連續未消散週期。來源結束清空全部狀態並發布 `offline`。

#### Scenario: 同一段片段內連續兩個週期未消散
- **WHEN** `C = 90`，來源開始後連續兩輪綠燈起點相隔 88 秒，且都判定 `uncleared`
- **THEN** 第二個週期結束後狀態 SHALL 為 `congested`、`consecutive_uncleared` SHALL 為 2、`cycle_length_s` SHALL 為 88

#### Scenario: 相接片段之間沒有漏掉週期
- **WHEN** `C = 120`，相接片段中各有一個已判讀週期，綠燈起點（影片時間）相隔 125 秒，兩者都判定 `uncleared`，且此前沒有累積
- **THEN** 狀態 SHALL 延續為 `congested`、`consecutive_uncleared` SHALL 為 2

#### Scenario: 相接處漏掉一個週期
- **WHEN** `C = 120`，兩個已判讀週期的綠燈開始相隔 240 秒，且後者判定 `uncleared`
- **THEN** `consecutive_uncleared` SHALL 先歸零再加 1，結果為 1、狀態為 `queued`，`cycle_length_s` SHALL 為 `null`，`cycles` SHALL 僅含後者

#### Scenario: 開放下界與封閉上界
- **WHEN** 已校準的 `C = 120` 且來源、時段及播放輪次不變
- **THEN** `Δ = 180` 秒 SHALL 視為連續；`Δ = 90`、`0`、負值或大於 180 秒 SHALL 重置連續數與週期紀錄

#### Scenario: 更換時段的有效週期設定
- **WHEN** 由 `C = 120` 切換到 sidecar 指定 `C = 80` 的片段，後段首輪與上一段末輪相隔 100 秒
- **THEN** 即使間隔落在兩者範圍內，SHALL 從後段首輪重新累積；後續相隔 160 秒亦 SHALL 判為不連續

#### Scenario: 重播循環
- **WHEN** 播放清單循環回到第一段，第一個可判讀週期為未消散（含重播同一個週期、影片時間完全相同）
- **THEN** `consecutive_uncleared` SHALL 為 1、狀態為 `queued`、`cycle_length_s = null`，`cycles` 只含新一輪第一個週期，SHALL NOT 延續上一輪的連續數

#### Scenario: 消散後歸零
- **WHEN** 狀態為 `congested` 時，下一個連續週期判定已消散
- **THEN** `consecutive_uncleared` SHALL 歸零、狀態 SHALL 為 `clear`，`cycles` SHALL 只含本次消散週期；前次連續的實測 `cycle_length_s` 仍可帶值

#### Scenario: 影像來源結束
- **WHEN** 影像來源回報任何結束原因
- **THEN** 狀態 SHALL 為 `offline`、`consecutive_uncleared` SHALL 歸零、`cycles` SHALL 為 `[]`，`t_prev`、`cycle_length_s` 與影格快取 SHALL 清除

### Requirement: 發布 queue.event
cctv-service SHALL 由同一攝影機的 worker 依序向 Kafka `queue.event` 發布每個已完成判讀的週期及每次來源結束的事件，key 為 `camera_id`，內容依 `kafka-messaging` 契約。`cycles` 依上述狀態機保留 0–2 筆，時間由舊到新。同鏡頭不同事件的 `observed_at` SHALL 嚴格遞增。Kafka broker 由 `KAFKA_BOOTSTRAP_SERVERS` 設定。

#### Scenario: 週期判讀後發布
- **WHEN** 某攝影機完成一個週期的判讀
- **THEN** SHALL 發布一筆 `state` 為 `clear`、`queued` 或 `congested` 的事件，`cycles` 的最後一筆 SHALL 為本週期，`snapshot_url` SHALL 為 `/cctv/cameras/<camera_id>/snapshot.jpg`，`source` SHALL 為目前來源（`replay` 或 `live`）

#### Scenario: 來源結束時發布
- **WHEN** 影像來源回報結束（含即時擷取正常結束的 `segment_ended`）
- **THEN** worker SHALL 以結束來源的 `source` 發布唯一且最後一筆 `state = "offline"` 事件，`reason` 為結束原因、`cycles = []`、`consecutive_uncleared = 0`、`cycle_length_s = null`、`snapshot_url = null`

#### Scenario: Kafka 無法連線
- **WHEN** 發布事件時 Kafka 無法連線
- **THEN** SHALL 記 ERROR log，處理中的來源繼續執行；結束中的來源仍完成清理並確認停止，SHALL NOT 無限等待 broker

### Requirement: 來源結束與控制命令排序
同一支攝影機的控制命令 SHALL 序列化。API 只負責預檢和發出命令，SHALL NOT 直接發 Kafka 事件。worker 收到停止要求後 SHALL 停止接收影格、捨棄尚未提交的判讀並結束讀取。已提交的週期事件 SHALL 排在結束事件之前；worker 完成該來源的 `offline` 發布嘗試後才能確認停止或接手新來源。停止與自然結束競爭時，以先進入結束流程的原因為準。

#### Scenario: 停止與週期判讀競爭
- **WHEN** 週期推論尚未完成時收到 stop，結果在停止後才返回
- **THEN** 舊來源 SHALL 只結束一次，`offline` 後 SHALL NOT 再送該來源的週期事件或寫入畫面；HTTP 成功回應 SHALL 晚於 worker 停止確認

#### Scenario: 已提交事件後立刻停止
- **WHEN** worker 剛提交 `congested` 後就收到停止命令
- **THEN** 最後一筆 SHALL 為 `observed_at` 嚴格較晚的 `offline`，即使兩次讀到相同時鐘刻度也不得共用相同時間戳

### Requirement: 去識別化辨識畫面
cctv-service SHALL 提供 `GET /cameras/{camera_id}/snapshot.jpg`，不帶參數時回傳目前來源最近處理的 JPEG。帶 `observedAt` 時只可回傳該次週期結束的去識別化定格。每支鏡頭只保留最新處理畫面與最後一次已判讀週期的定格，定格及其事件時間在發送事件前一起更新，停止或切來源時一起清除。回應 SHALL 帶 `Cache-Control: no-store`。畫面 SHALL 疊上車道多邊形、停止線、追蹤框與原車列標記；回傳前 SHALL 對所有 `person` 框，以及每個車輛框下方 35% 的區域套用高斯模糊。服務 SHALL NOT 提供原始影片或未模糊的影格。

#### Scenario: 取得辨識畫面
- **WHEN** 目前執行中的來源已處理過至少一個影格，請求不帶 `observedAt` 的 snapshot
- **THEN** SHALL 回 HTTP 200、`Content-Type: image/jpeg`，畫面中的人物與車牌區域已模糊

#### Scenario: 取回該輪判讀畫面
- **WHEN** 請求的 `observedAt` 與同一攝影機快取中最後完成的週期事件時間相符，即使已經讀到下一個影格
- **THEN** SHALL 回 200 和對應週期綠燈結束時的去識別化 JPEG，不得改用較新的畫面

#### Scenario: 舊連結不能讀到另一輪或另一來源的畫面
- **WHEN** 原定格已被新週期取代、已切換播放清單或已停止，仍用舊 `observedAt` 取圖
- **THEN** SHALL 回 404，SHALL NOT 改回傳最近影格

#### Scenario: 尚無影格
- **WHEN** 目前來源尚未處理任何影格、已停止或 `camera_id` 不存在
- **THEN** SHALL 回 HTTP 404

### Requirement: cctv-service HTTP API
cctv-service SHALL 提供下列 HTTP 端點：
- `GET /health`：`status`、`service: "cctv-service"`、`model_loaded`、`cameras` 數量。
- `GET /cameras`：每支攝影機的 `camera_id`、`state`、`consecutive_uncleared`、`source`（`replay`、`live` 或 `idle`）、`session_id`（僅重播有值）、`observed_at`、`last_reason`。新來源開始時清除前一來源的事件時間及原因；尚無判讀時 `state=offline`、連續數 0、`observed_at=null`，不額外發布。來源結束後 `last_reason` 為結束原因。
- `POST /cameras/{camera_id}/replay`：body `{"session_ids": [str, ...]}`，至少 1 個，取代播放清單。
- `POST /cameras/{camera_id}/stop`：停止目前來源。
- `POST /cameras/{camera_id}/live-segment`：body `{"duration_s": int}`，1–150 秒。

切換來源前 SHALL 通過參數、攝影機、模型、衝突及來源預檢。`stop` 不需模型或相位。拒絕時 SHALL NOT 改變來源或發布事件。

#### Scenario: 重播清單參數不合法
- **WHEN** 已知攝影機的 `session_ids` 為空或任一 ID 不符合錄製時的 `YYYYMMDDTHHMMSS` 格式
- **THEN** API SHALL 回 HTTP 422，SHALL NOT 開啟檔案或改變來源

#### Scenario: 切換重播清單
- **WHEN** 攝影機正在重播清單 A，`POST /cameras/T000123/replay` 指定通過預檢的清單 B
- **THEN** SHALL 先等 A 的 worker 以 `stopped` 結束並確認，再重置狀態機、追蹤器與畫面，開始 B 並回 200；從 idle 開始 B 時 SHALL NOT 為 idle 發布事件

#### Scenario: 接受即時擷取
- **WHEN** `POST /cameras/T000123/live-segment` 通過預檢，原有重播已結束或原本為 idle
- **THEN** worker 接手後 SHALL 回 HTTP 202，`source=live` 包含等待取流期間，不表示已收到首幀

#### Scenario: 即時取流啟動失敗
- **WHEN** 即時請求已接受，但開始分析前遇到未回應、HTTP 429、輪詢逾時、開啟或首幀讀取失敗、首幀逾時
- **THEN** worker SHALL 以 `source=live` 及對應 `reason` 發布一次 `offline`，回到 idle；`GET /cameras` SHALL 顯示 `state=offline`、`last_reason` 與結束時間，SHALL NOT 自動重試或恢復重播

#### Scenario: 停止來源
- **WHEN** `POST /cameras/T000123/stop` 發生在取流中、重播中或即時分析中，且停止要求先進入結束流程
- **THEN** worker SHALL 以 `reason=stopped` 結束；API 等待其確認後 SHALL 回 HTTP 200，此時來源為 idle

#### Scenario: 停止 idle 的攝影機
- **WHEN** 呼叫 `POST /cameras/T000123/stop`，但該攝影機是 idle
- **THEN** SHALL 回 HTTP 200，SHALL NOT 發布事件

#### Scenario: 未知攝影機
- **WHEN** `camera_id` 不存在，請求 snapshot 或以合法參數 POST 至 `replay`、`stop`、`live-segment` 任一端點
- **THEN** SHALL 回 HTTP 404

#### Scenario: 即時擷取進行中再次要求
- **WHEN** 同一攝影機已有即時擷取在取流或分析中，又收到 `POST /cameras/{camera_id}/live-segment` 或 `POST /cameras/{camera_id}/replay`
- **THEN** SHALL 回 HTTP 409，SHALL NOT 改變目前的來源

#### Scenario: 模型未載入
- **WHEN** `model_loaded` 為 `false` 時，對已設定的攝影機以合法參數呼叫 replay 或 live-segment
- **THEN** SHALL 回 HTTP 503

