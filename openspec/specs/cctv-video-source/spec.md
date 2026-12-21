# cctv-video-source Specification

## Purpose

定義 cctv-service 的影像來源：查詢 TDX 臺北市 CCTV 清單、攝影機設定檔、播放頁取流與每次最多 150 秒的片段錄製、已標註片段的重播與預檢、單段即時擷取，以及來源結束原因的回報。

## Requirements
### Requirement: TDX 臺北市 CCTV 清單查詢
系統 SHALL 提供 `backend/cctv-service/scripts/list_tdx_cctv.py`，以 `TDX_CLIENT_ID` / `TDX_CLIENT_SECRET` 取得 token 後呼叫 TDX `basic/v2/Road/Traffic/CCTV/City/Taipei`，把結果輸出為 CSV，供選定監測攝影機。

#### Scenario: 成功列出攝影機
- **WHEN** 已設定 TDX 憑證並執行 `uv run python scripts/list_tdx_cctv.py --out <path>`
- **THEN** SHALL 寫出 CSV，每列一支攝影機，欄位至少包含 `CCTVID`、`RoadName`、`RoadDirection`、`PositionLat`、`PositionLon`、`VideoStreamURL`、`ccd_id`
- **AND** `ccd_id` SHALL 取自 `VideoStreamURL` 查詢字串的 `id` 參數（例如 `...index.html?id=001` → `001`）；無法解析時 SHALL 為空字串

#### Scenario: 缺少 TDX 憑證
- **WHEN** `TDX_CLIENT_ID` 或 `TDX_CLIENT_SECRET` 未設定
- **THEN** 腳本 SHALL 以非零 exit code 結束，錯誤訊息 SHALL 指出缺少的環境變數，且 SHALL NOT 發出任何網路請求

### Requirement: 攝影機設定檔
cctv-service SHALL 從 `backend/cctv-service/config/cameras.json` 載入監測攝影機設定。每支攝影機 SHALL 包含：`camera_id`（唯一的 TDX `CCTVID`，非空且為單一安全路徑段）、`ccd_id`、`name`（去除前後空白後非空）、`intersection`（`lat`、`lng`）、`approach_bearing_deg`（被監測方向的行進方位角，0 為正北、順時針，範圍 `[0, 360)`）、`cycle_length_s`（該路口的號誌週期秒數，> 0，用於判斷週期是否連續）、`lane_polygon`（像素座標，至少 3 點）、`stop_line`（兩個像素點）、`upstream_side_point`（停止線上游側的一個像素點）、`signal_roi`（`[x, y, w, h]` 或 `null`）、`replay_clips`（重播清單，錄製片段 `session_id` 陣列，依播放順序排列，可為空）。

選定路口前 SHALL 分別量測尖峰、離峰的相鄰綠燈起點間隔 `P`，確認各時段的有效週期設定 `C` 符合 `0.75C < P ≤ 1.5C`。預設使用攝影機的 `cycle_length_s`；重播片段可在 sidecar 填入正數 `cycle_length_s` 覆寫，僅適用該段。超界的時段 SHALL 先重新校準或換路口，SHALL NOT 直接用不適用的 `C` 認定跨段連續。

#### Scenario: 設定有效
- **WHEN** cctv-service 啟動且設定檔每支攝影機欄位齊全、格式正確
- **THEN** SHALL 為每支攝影機建立一個 worker，`GET /cameras` SHALL 列出所有 `camera_id`

#### Scenario: 設定無效
- **WHEN** 任一攝影機缺少必填欄位、`camera_id` 重複或格式不符、`name` 為空白、`cycle_length_s` 不是正數、`approach_bearing_deg` 超出範圍、`lane_polygon` 少於 3 點、`stop_line` 不是兩個點，或 `upstream_side_point` 剛好落在停止線上
- **THEN** cctv-service SHALL 啟動失敗，錯誤訊息 SHALL 包含該 `camera_id`（缺少時以設定列序號代替）與出錯的欄位名稱

#### Scenario: 週期設定不符合時段
- **WHEN** 預設 `C=120`，離峰實測週期為 80 秒，或恰落在下界 90 秒
- **THEN** 該時段 SHALL 重新校準；例如 80 秒的片段填入 `cycle_length_s: 80` 後，漏一輪的間隔 160 秒 SHALL 超過上限 120 秒

### Requirement: 播放頁取流 client
系統 SHALL 提供 `backend/cctv-service/src/taipei_player.py`，依臺北市公開播放頁的程序取得 HLS 串流位址：`GET /live/_api/camera/by-ccd/{ccd_id}` 取得 `fqid`、`name`、`state` → `POST /api/initVideoWithIP` → 每 2 秒 `POST /api/checkVideoStatus`，最多 30 次，直到 `status == "ready"` 並取得 `path`。`path` 為相對路徑時 SHALL 以播放頁 URL 為基準解析成絕對 URL。client SHALL NOT 自動重試。失敗時 SHALL 以可區分的錯誤回報原因：`camera_not_responding`（`state` 不是 `Responding`）、`rate_limited`（上述三個 HTTP API 任一回傳 429）、`poll_timeout`（30 次仍未 ready）、`stream_open_failed`（其他非 2xx、回應無效、連線錯誤或單次請求逾時）。

#### Scenario: 取得串流位址
- **WHEN** 攝影機 `state` 為 `Responding`，且輪詢到第 3 次時回傳 `status == "ready"`
- **THEN** client SHALL 回傳 HLS 絕對 URL，總共只發出 1 次 `by-ccd`、1 次 `initVideoWithIP`、3 次 `checkVideoStatus`

#### Scenario: 輪詢逾時
- **WHEN** 輪詢 30 次都沒有 `status == "ready"`
- **THEN** client SHALL 回報 `poll_timeout`，SHALL NOT 再發出請求

#### Scenario: 被限流
- **WHEN** `by-ccd`、`initVideoWithIP` 或 `checkVideoStatus` 回應 HTTP 429
- **THEN** client SHALL 立即回報 `rate_limited`，SHALL NOT 重試

### Requirement: 片段錄製每次最多 150 秒
系統 SHALL 提供 `backend/cctv-service/scripts/record_cctv_clip.py`，以播放頁取流 client 取得串流後錄製一段影片。`--duration` SHALL 為 1–150 的整數秒；單次只錄一段。失敗時 SHALL 印出原因、以非零 exit code 結束且不自動重試。第一幀前失敗 SHALL NOT 留下影片或 sidecar。

#### Scenario: 正常錄製
- **WHEN** 執行 `uv run python scripts/record_cctv_clip.py --camera-id T000123 --ccd-id 123 --duration 150`，且攝影機狀態為 `Responding`
- **THEN** SHALL 寫出 `<CCTV_CLIPS_DIR>/<camera_id>/<session_id>.mp4`（`CCTV_CLIPS_DIR` 預設為 repo 根目錄的 `data/cctv/clips`），`session_id` 為第一個影格寫入時的本地時間（格式 `YYYYMMDDTHHMMSS`）
- **AND** SHALL 另寫同名 `.json` sidecar，至少包含 `camera_id`、`ccd_id`、`session_id`、`started_at`（第一個影格的時間，ISO 8601、含時區偏移）、`duration_s`、`fps`、`width`、`height`、`truncated`（正常錄完為 `false`）
- **AND** 新錄影（含中斷保留片段）SHALL 另記 `capture_offsets_us`，依寫入順序每幀一個相對首幀的標準化播放時間（整數微秒）；布林值 `capture_time_estimated` SHALL 記錄寫入的影格中是否曾以估算時間替代原始時間或重設時基
- **AND** `duration_s` 仍依寫入幀數除以幀率，並以請求秒數為上限（幀數取整可差半幀）；人工標註與重播仍依 MP4 時間

#### Scenario: 離線校準不得誤用壓縮時間
- **WHEN** `check_cctv_signal.py` 讀到與本段相符的 `capture_offsets_us`，影格完整、未標記估算且相鄰間隔均小於 1 秒
- **THEN** SHALL 用這組時間抽樣、確認燈色及計算 P，清楚說明不是 MP4 標註時間；不改寫檔案

#### Scenario: 無法確認號誌連續
- **WHEN** `capture_offsets_us` 與片段 ID 或幀數不符、型別或範圍錯誤、不是從零遞增，或任何相鄰時間差 ≥ 1 秒（燈色穩定窗）
- **THEN** 校準工具 SHALL 回傳非零並說明原因，不報 P、不退回名目幀率

#### Scenario: 正規化掩蓋時間跳變
- **WHEN** 已寫入的影格曾因 PTS 缺失、重複、倒退或大幅跳變而補時或重設時基
- **THEN** 即時播放仍按原邏輯推進；`capture_time_estimated` SHALL 為 `true`。即使正規化後相鄰間隔都小於 1 秒，校準工具仍 SHALL 拒算 P
- **AND** 標記不是布林值、或有標記卻缺 `capture_offsets_us` 時也 SHALL 拒算 P

#### Scenario: 舊錄影沒有擷取時間
- **WHEN** 影片無 sidecar，或舊 sidecar 未含上述兩個擷取時間欄位
- **THEN** SHALL 保留 MP4 時間檢查，並提示無擷取時間、須核對缺幀

#### Scenario: 舊錄影只有擷取時間
- **WHEN** 舊片僅有擷取時間序列、無估算標記
- **THEN** SHALL 保留時間序列驗證與缺幀防護，並提示無法確認有無重設時基

#### Scenario: 錄製長度無效
- **WHEN** `--duration` 不是 1–150 的整數
- **THEN** 腳本 SHALL 在發出任何網路請求前以非零 exit code 結束，並說明允許範圍

#### Scenario: 攝影機未回應
- **WHEN** 攝影機資訊的 `state` 不是 `Responding`
- **THEN** 腳本 SHALL 以非零 exit code 結束、輸出該 `state`，且 SHALL NOT 建立影片檔

#### Scenario: 取流時被限流
- **WHEN** 播放頁取流 client 收到 HTTP 429
- **THEN** 腳本 SHALL 回報 `rate_limited`，SHALL NOT 開啟 HLS 或建立影片檔

#### Scenario: 取流逾時或無法取得首幀
- **WHEN** 尚未寫入影格時輪詢逾時、串流無法開啟、讀取失敗或首幀逾時
- **THEN** 腳本 SHALL 分別回報 `poll_timeout`、`stream_open_failed`、`stream_open_failed` 或 `frame_timeout`，SHALL NOT 建立影片檔

#### Scenario: 錄製途中中斷
- **WHEN** 已寫入部分影格、尚未錄滿，讀取器明確失敗或連續 `CCTV_FRAME_TIMEOUT_S` 秒未取得新影格
- **THEN** 腳本 SHALL 停止讀取，保留已寫出的影片，在 sidecar 記錄實際 `duration_s`、`truncated: true` 與 `reason`（讀取失敗或提前結束為 `stream_open_failed`，等不到影格為 `frame_timeout`）
- **AND** SHALL NOT 從解碼器讀取失敗推定 HTTP 429

#### Scenario: 不自動連續錄製
- **WHEN** 一段錄製完成
- **THEN** 腳本 SHALL 結束，SHALL NOT 自動開始下一段

### Requirement: 重播來源
cctv-service SHALL 能以已錄製片段組成的播放清單作為影像來源（重播模式）。重播 SHALL 依影片時間戳以實際時間速度送出影格，清單中的片段依序播放，最後一段播完後 SHALL 從第一段循環，直到被切換或停止。每個處理影格 SHALL 帶兩個時間：`wall_time`（處理當下的 UTC 時間）與 `media_time`（該片段 sidecar 的 `started_at` 加上影格時間戳）。每換一段，來源 SHALL 通知 queue analysis 重建追蹤器、重啟暖機並傳入該段有效 `C`；循環回第一段另明示新一輪。

清單 SHALL 依同一攝影機的拍攝時間先後排列，片段不得重疊。切換前 SHALL 預檢整份清單的檔案、sidecar（含正確 ID、帶時區的 `started_at`、實際長度與選填週期）及標註；只允許已標註的有效週期或明示 `no_valid_cycle: true` 的無樣本片段，且整份清單至少有一個有效週期。

重播、標註與週期間隔都依 MP4 時間，因此有標註的片段若附擷取時間，預檢 SHALL 用與離線校準相同的規則確認時間可信（與本段相符、未標記估算、相鄰影格間隔 < 1 秒），且每幀的 MP4 時間與擷取時間相差 SHALL NOT 超過片長的 5%。沒有擷取時間的舊片與合成素材無從比對，SHALL 照常接受。無樣本片段不產生週期，不做此項檢查。

#### Scenario: 依實際時間重播
- **WHEN** 重播一段 30 fps、長 150 秒的片段
- **THEN** 一輪重播 SHALL 約需 150 秒（容許 ±5%），每個處理影格 SHALL 附上 `wall_time` 與 `media_time`

#### Scenario: 循環時影片時間倒退
- **WHEN** 播放清單最後一段播完、回到第一段
- **THEN** 新影格的 `media_time` SHALL 為第一段的原始拍攝時間（早於前一個影格），SHALL NOT 改寫成接續的時間
- **AND** SHALL 通知狀態機清除上一輪的連續記錄，SHALL NOT 因循環發布 `offline`

#### Scenario: 片段不存在
- **WHEN** 要求重播的任一 `session_id` 在 `CCTV_CLIPS_DIR/<camera_id>/` 下找不到對應 `.mp4` 或 sidecar
- **THEN** SHALL 回報錯誤（API 回 404，訊息列出找不到的 `session_id`），目前的來源維持不變

#### Scenario: 清單不適合重播
- **WHEN** 片段重疊、時間倒序、sidecar 不符、缺標註且無明確無樣本標記、同時有標記和標註、有標註的片段時間失真，或整份清單沒有可判讀週期
- **THEN** API SHALL 回 409，指出原因與相關 `session_id`，SHALL NOT 停掉目前來源

#### Scenario: MP4 時間失真的片段
- **WHEN** 有標註的片段擷取時間為 150 秒，因漏幀或標頭幀率不準，MP4 只有 73 秒或長達 1.7 倍
- **THEN** SHALL 拒絕並指出 `session_id` 與原因，SHALL NOT 以失真的綠燈長度或週期間隔判讀

#### Scenario: 播放中讀取失敗
- **WHEN** 重播途中某段片段無法讀取
- **THEN** SHALL 停止重播並回報 `stream_open_failed`

### Requirement: 單段即時擷取
cctv-service SHALL 支援以播放頁取流 client 擷取一段 1–150 整數秒的即時影像並即時分析，`media_time` 等於 `wall_time`。同一支攝影機同時間 SHALL 只有一個來源：通過預檢的即時擷取 SHALL 先以 `stopped` 結束正在進行的重播再開始取流；即時擷取結束後攝影機 SHALL 回到 idle，SHALL NOT 自動恢復重播。

#### Scenario: 擷取一段
- **WHEN** 對設有 `signal_roi` 的攝影機要求即時擷取 `1 ≤ duration_s ≤ 150` 且取流成功
- **THEN** SHALL 取得串流並分析到 `duration_s` 秒或可確認的自然結束為止，之後停止取流並回報 `segment_ended`，SHALL NOT 自動續接

#### Scenario: 取代正在進行的重播
- **WHEN** 攝影機正在重播時，即時擷取要求通過參數、模型及相位來源檢查
- **THEN** SHALL 待 worker 以 `stopped` 結束舊重播後才取流；若取流失敗 SHALL 回報實際原因並回到 idle，SHALL NOT 恢復舊清單

#### Scenario: 擷取長度無效
- **WHEN** `duration_s` 不是 1–150 的整數
- **THEN** SHALL 拒絕（API 回 422），SHALL NOT 發出取流請求或改變原來源

### Requirement: 有界的開啟與讀幀等待
錄製腳本及服務 SHALL 對開啟與讀取設定有限期限。讀取器開啟後，首幀及相鄰影格等待 SHALL 受 `CCTV_FRAME_TIMEOUT_S`（預設 10 秒）限制。錄製與即時擷取的長度從首幀以單調時鐘計時。即使底層讀取阻塞，SHALL 能於停止、片段期限或影格逾時中最先發生者終止讀取、釋放資源並丟棄遲到影格。開啟失敗或開啟逾時為 `stream_open_failed`。

#### Scenario: 讀取無限阻塞
- **WHEN** 模擬讀取器開啟後一直不返回，且沒有更早的停止或片段期限
- **THEN** 到 `CCTV_FRAME_TIMEOUT_S` 時 SHALL 解除阻塞或終止讀取程序並回報 `frame_timeout`，SHALL NOT 等待下一幀返回才檢查逾時

#### Scenario: 片段期限先到
- **WHEN** 已取到首幀，下一幀阻塞時距片段上限僅剩 2 秒、影格逾時尚有 10 秒
- **THEN** 2 秒後 SHALL 以錄製完成或即時 `segment_ended` 結束，SHALL NOT 延長擷取或誤報 `frame_timeout`

### Requirement: 影像來源結束偵測
影像來源 SHALL 在結束時回報下列七種原因之一：`camera_not_responding`、`rate_limited`（限播放頁 API 回傳 429）、`poll_timeout`、`stream_open_failed`（取流、開啟、HLS 讀取或重播檔案讀取失敗）、`frame_timeout`、`segment_ended`（即時擷取正常結束）、`stopped`（被 API 停止、切換重播清單或被即時擷取取代）。重播正常換段與循環 SHALL NOT 視為來源結束。

#### Scenario: 影格逾時
- **WHEN** 影格等待先於片段期限及停止要求逾時
- **THEN** SHALL 停止該來源並回報 `frame_timeout`

#### Scenario: HLS 提前讀取失敗
- **WHEN** HLS 解碼器在期限前回報讀取失敗，未明確證實是自然結束
- **THEN** SHALL 回報 `stream_open_failed`，SHALL NOT 猜測為 `rate_limited` 或 `segment_ended`

#### Scenario: 即時擷取正常結束
- **WHEN** 即時擷取達到要求的 `duration_s`
- **THEN** SHALL 停止取流並回報 `segment_ended`

#### Scenario: 被 API 停止
- **WHEN** 對尚在取流或讀取影格的攝影機呼叫停止，且來源尚未進入結束流程
- **THEN** SHALL 停止讀取並回報 `stopped`

