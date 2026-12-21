> 暫緩中，沒有排程。括號內為 `add-cctv-queue-detection` 的原任務編號。Python 指令一律用 `uv run`。

## 1. 選點與校準

- [ ] 1.1（原 3.1）在 `backend/cctv-service/` 執行 `uv run python scripts/list_tdx_cctv.py --out <path>`，對照同向 VD 車速與 `references/cctv-daylight-calibration.md` 挑選候選路口；檢查停止線、停等區、號誌能見度。以 `uv run python scripts/check_cctv_signal.py` 分別量測尖峰與離峰的相鄰綠燈起點間隔 `P`，優先挑約 ≤ 90 秒的路口。只採用有逐幀擷取時間且未估算的片段
- [ ] 1.2（原 3.2）在不納入版控的 `data/cctv/cameras.field.json` 為選定鏡頭填寫設定（車道、停止線、上游點、號誌 ROI、路口座標、行進方位角、`cycle_length_s`）。確認各時段 `0.75C < P ≤ 1.5C`；不符時改用校準後的 `C`、在片段 sidecar 覆寫或換路口。即時擷取限符合攝影機設定的時段
- [ ] 1.3（原 3.2）以至少 3 輛、2 種以上車種的過線畫面核對停止線、車道與上游點。在 `backend/multiagent-service/` 執行 `uv run python scripts/check_cctv_approach.py --cameras ../../data/cctv/cameras.field.json` 核對進入路段。把實測值、適用時段、核對依據與路段寫入 `references/cctv-daylight-calibration.md`；不採用的鏡頭也記錄原因

## 2. 錄製、標註與切分

- [ ] 2.1（原 3.4）回到 `backend/cctv-service/`，尖峰與離峰分日以 `uv run python scripts/record_cctv_clip.py` 分段錄製，取得至少 60 個可用週期，涵蓋 `smooth`、`normal_wait`、`congested`。Demo 準備至少 3 個連續未消散週期，不足時選取相接片段，確認未跨時制、無重疊且未漏輪
- [ ] 2.2（原 3.5）逐週期填寫 `dataset/labels.csv`；略過首幀後未滿 1 秒開始或跨段的綠燈。整段沒有可用週期時只在 sidecar 標記 `no_valid_cycle: true`，不建立假樣本、不進切分。擷取時間未通過檢查的片段重錄，不修改秒數
- [ ] 2.3（原 3.6）依 `session_id` 建立 `dataset/splits.json`：兩組非空且不重複，相接的 Demo 有效片段同組；測試集至少 20 個週期、其中至少 5 個 `uncleared = 1`（盡量 8 個以上），開發集保留兩類
- [ ] 2.4 把候選設定存成 `reports/cameras.json`，`replay_clips` 填 Demo 片段。在第一次訓練前單獨提交標註、切分與這份設定，記下 commit

## 3. 訓練與評估

- [ ] 3.1（原 6.4）以 `--cameras reports/cameras.json` 執行 `uv run python scripts/train_queue_classifier.py` 與 `uv run python scripts/evaluate_queue.py`，把模型、規則文字與評估報告納入版控。未達標時保留 FAIL 報告，正式清單維持空白
- [ ] 3.2（原 10.4）逐筆回看評估報告中的誤判週期，整理原因（遮擋、ID 切換、機車漏檢等），寫入 `reports/error-analysis.md`。沒有誤判但 MAE 未達標時，說明車數誤差來源

## 4. 實拍 Demo 驗收與啟用

- [ ] 4.1（原 10.2）在隔離 Compose 掛載 `reports/cameras.json`、標註與模型，固定可改道的配送起訖點，分別在各次判讀後重新查詢。先重播正常片段，再切換至至少 3 個連續未消散週期的素材：首輪 1–7 輛未消散加 ¼ 週期（≥ 8 輛加 1 週期）、第二輪與第三輪均加 1 週期；確認改道後可點原路線鏡頭、週期／車程正確，循環首輪回 `queued` 且只見一筆。另操作切換路線、重新選點與編輯起訖文字，確認面板關閉
- [ ] 4.2 更新 `references/cctv-queue-acceptance.md`：記錄定案 commit、模型 SHA-256、鏡頭、方向、時段、測試週期數、未消散週期數、MAE、F1、混淆矩陣與實拍 Demo 結果，並依結果更新「實地辨識準確度尚未驗收」的說明
- [ ] 4.3 評估 PASS 且 4.1 通過時，才把鏡頭寫入 `config/cameras.json`（`replay_clips` 為空陣列），重建 cctv-service，確認啟動後保持 idle。同步更新 `backend/cctv-service/README.md` 中「沒有已校準鏡頭」與「清單維持空白」的說明。未達標時確認正式清單仍為空陣列
