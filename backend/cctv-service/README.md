# CCTV queue detection

Run commands here, always via `uv` (Python 3.12). Use `uv sync --frozen`,
`uv run pytest`, and `uv run python main.py`. The API listens on
`http://127.0.0.1:8010`. Compose publishes it only on loopback. The web
proxy exposes **only** the processed snapshot GET, never the controls.

The repository starts with no calibrated cameras or human annotations.
`GET /health` reports `model_loaded: false` until a trained decision tree
exists. No model means no automatic replay and HTTP 503 for start requests
on configured cameras. The route service does not depend on this service.

CPU PyTorch and torchvision come from the explicit PyTorch CPU index.
The torch cap keeps the MobileNet checkpoint bundled with Deep SORT readable
without turning off weights-only loading. The tests load it on CPU.
The Docker build downloads YOLO once. For local use, allow the first model
load to download `yolo26n.pt` or set `YOLO_WEIGHTS` to a trusted local file.
Use only locally trained, trusted joblib artifacts. Do not commit raw video,
credentials or YOLO weights.

## 選點與錄影

以下指令從 `backend/cctv-service` 執行。只在查詢候選清單時需要
`TDX_CLIENT_ID`、`TDX_CLIENT_SECRET`，不要把憑證或原始影片放入 image。

```powershell
uv run --env-file ../../.env python scripts/list_tdx_cctv.py --out ../../data/cctv/cameras.csv
uv run python scripts/record_cctv_clip.py --camera-id <CCTVID> --ccd-id <播放頁id> --duration 150
```

每次只取 1–150 整數秒，不自動續錄。無首幀不留檔；部分中斷會保留能讀取的
內容、以非零代碼退出並標記 `truncated` 和 `reason`。錄影存在
`CCTV_CLIPS_DIR/<camera_id>/<YYYYMMDDTHHMMSS>.mp4`（預設目錄
`../../data/cctv/clips`）和同名 JSON，時間以首幀的當地時間為準。
檔名必須和 sidecar 的 `session_id` 及 `started_at` 當地日期時間（精確到秒）一致。
不要將不同相機錄到同一個 session ID，也不要在公開 Demo 播放原片。

新錄影在本機 sidecar 加記 `capture_offsets_us`，逐幀保留相對首幀的播放時間
（微秒）。固定幀率 MP4 遇到缺幀會壓短車流與號誌時間，不能直接拿來校準。
`check_cctv_signal.py` 用該序列抽幀、量 P；若時間無效或幀間相隔達 1 秒，
整段不報 P。寫入的幀若有時間戳遺失、重複、倒退或跳變而補時、重設時基，
`capture_time_estimated` 為 true；即使補時後連續也不報 P。只有時間序列的
舊片會提示無法核對時基修補，兩欄都缺的舊片只顯示 MP4 時間並提示人工核對。
有標註的片段在重播、訓練與評估前也用同一套規則檢查，並要求 MP4 時間與擷取時間
相差不超過片長的 5%；不符時重播 API 回 409，訓練與評估中止。標了 `no_valid_cycle`
的片段不受限。這類影片需要重錄，不能靠修改秒數補救。
**校準秒數不是標註秒數**：重播、人工標註仍依 MP4 時間。`duration_s` 是幀數
除以幀率，再以請求秒數為上限；幀數取整可能差半幀。

1. 比對 VD 車速與流量，找能看清停止線、車道和號誌的固定角度鏡頭。
   分別量測尖峰及離峰相鄰兩次綠燈起點間隔 P，記下方向、時段及時制；
   選擇使 `0.75C < P <= 1.5C` 成立的 C。不同時制的片段可在 sidecar
   指定正的 `cycle_length_s`；即時模式只在符合相機設定的時段使用。
   可先用 `uv run python scripts/check_cctv_signal.py <錄下的.mp4> --roi X Y W H --cycle-length-s 90`
   檢查同段綠燈起點間隔（90 僅為示例，可省略整個 `--cycle-length-s` 參數）。
   工具用與即時模式相同的 ROI 判讀規則，不寫入任何設定或標註。起點不足兩個、
   讀取失敗或實測間隔超出指定範圍會回傳 1。請人工確認燈號、方向及中間未漏輪；
   即使量到起點間隔，跨段或片尾未結束的綠燈也不能拿來標註。
2. 在 `config/cameras.json` 陣列中每支鏡頭填一個物件。下例只示範
   欄位，數值並非實測，請用原始解析度的像素校準。停止線兩點須相異，
   上游參考點不可在線上。座標取路口，而非拍攝點；方向為車輛進入路口的
   方位角（北 0、東 90）。`signal_roi` 為綠燈的 [x, y, 寬, 高]，
   無法辨識時填 null，僅允許重播。

```json
{
  "camera_id": "EXAMPLE", "ccd_id": "000", "name": "示意路口東向",
  "intersection": {"lat": 25.04, "lng": 121.54},
  "approach_bearing_deg": 90, "cycle_length_s": 80,
  "lane_polygon": [[100,300],[230,300],[400,600],[40,600]],
  "stop_line": [[100,300],[230,300]], "upstream_side_point": [160,400],
  "signal_roi": [110,50,16,20], "replay_clips": []
}
```

3. 在 `../multiagent-service` 設定 `DATABASE_URL` 後執行
   `uv run python scripts/check_cctv_approach.py`。用路名、方位角及兩端座標核對
   實際進入路段，避開路口內的短連接線。調整座標或方向後重新檢查；只需重建並重啟
   cctv-service，路線服務收到下一筆判讀時會改用新的進入路段。

## 人工標註與訓練

依照 `dataset/labels.csv` 標頭，每個完整綠燈一列。秒數從該片首幀起算；
略過起點不足 1 秒或跨片的週期。只計綠燈開始已在上游車道的原車列，
末尾仍未越線者算剩餘，後到車不補入。人工判斷 `uncleared` 為 0 或 1。
整段沒有完整週期時，只在 sidecar 加 `"no_valid_cycle": true`，不建標籤、
不納入切分。空車列的完整週期不同於無樣本片段。

至少 60 個週期，涵蓋 `smooth`、`normal_wait`、`congested`。依 session
分組填 `dataset/splits.json` 的 `dev` 與 `test`；兩組不得重疊，相接的
Demo 片段留在同一組。開發集在排除偵測為空的原車列後仍須有兩類；
測試集至少 20 輪，其中至少 5 輪未消散。不要用測試集調整分類器。

```powershell
uv run python scripts/train_queue_classifier.py
uv run python scripts/evaluate_queue.py
```

檢查 `models/queue_tree.joblib`、`reports/queue_tree.txt` 以及
`reports/evaluation.{md,json}`。MAE > 2 或 F1 < 0.80 會回傳 1。
逐筆檢查誤判以區分遮擋、漏檢、追蹤 ID 改變等因素，寫在 `reports/error-analysis.md`；
`evaluation.md` 每次評估都會重寫。沒有實測資料時不提供分數。
Compose 內設定、標註、模型均在建置時複製，變更後要重建服務；
原片與 sidecar 則從主機唯讀掛載至 `/clips`。

## 操作與查驗

預設 `CCTV_MODE=replay`，依每支鏡頭的 `replay_clips` 時間順序循環；
`idle` 僅接受手動啟動。推論預設每秒 5 幀（`CCTV_PROCESS_FPS`），等幀
上限為 10 秒（`CCTV_FRAME_TIMEOUT_S`）。單機 Kafka 預設
`KAFKA_BOOTSTRAP_SERVERS=localhost:9092`；單機啟動 multiagent-service
時須自行設 `KAFKA_SUBSCRIBE_TOPICS=chat.request,route.request,geocode.request,queue.event`。
Compose 已設定。以下 PowerShell 以實際 ID 與片名（不含副檔名）代入：

```powershell
$base = 'http://127.0.0.1:8010'
$cam = "$base/cameras/<CCTVID>"
Invoke-RestMethod "$base/health"
Invoke-RestMethod "$base/cameras"
Invoke-RestMethod "$cam/replay" -Method Post -ContentType application/json -Body '{"session_ids":["20260101T090000"]}'
Invoke-RestMethod "$cam/stop" -Method Post
Invoke-RestMethod "$cam/live-segment" -Method Post -ContentType application/json -Body '{"duration_s":120}'
```

即時啟動回 202 不代表已取流，請從 `/cameras` 查 `source` 和
`last_reason`。即時期間切換須先 stop。週期定格只保留最新一張；
必須把事件的原始 UTC 字串做 URL 編碼後放入 `observedAt`，404 不應改取
其他畫面。每個週期結束後重新規劃才看得到新結果，這不是推播式導航。

### 車流等級與路線時間

消費端用最近一輪**轉綠當下的原車列**分級，不把綠燈期間後到的車算進去。
先看繁重條件；`state` 描述是否消散，`trafficLevel` 才是成本等級。例如 8 輛全數
通過仍是 `clear` / `heavy`。預設倍率下：

| 車流 | 判斷 | 加時 | 週期 120 秒時 |
|---|---|---|---|
| 稀少 | 0–1 輛、剩餘 0 且已消散 | 0 | 0 秒 |
| 普通 | 未達繁重，2–7 輛、首次未消化或仍有殘車 | ¼ 週期 | 30 秒 |
| 繁重 | ≥ 8 輛或連續至少兩輪未消化 | 1 週期 | 120 秒 |

首輪沒有實測間隔時用 `QUEUE_DEFAULT_CYCLE_S`（預設 120）。等級係數乘以週期
及 `QUEUE_PENALTY_CYCLES`（預設 1）。同一進入路段只取最大秒數；離線或
過期撤銷該鏡頭的貢獻，不代表道路沒車。加時是比較路線用的估值，不是實測延誤。

A*、路線排序及 ETA 共用行駛時間、途經號誌節點的停等（預設每個 20 秒，
不含起終點）與上述加時。每條路線的 `timeBreakdown` 皆為已包含的明細，
不另加一次；`queueBaseline` 只供比較。實拍候選值尚未部署；攝影機清單
維持空白，不會自動擷取或因選點紀錄而加時。

詳見[整合驗收與實測進度](../../references/cctv-queue-acceptance.md)。
