# CCTV 車流三級與號誌明細 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 讓 A*、候選排序、ETA 和改道比較反映同一筆車流與號誌成本，能看見加時來源。

**Architecture:** 由現有 13 欄 queue.event 在消費端衍生三級，沿用同向 edge 的最大加成與快照。RouteItem 帶選中路線的秒數明細，Kotlin 轉出 camelCase；前端只呈現，不重估。

**Tech Stack:** Python（uv）、Kotlin、TypeScript、React、OpenSpec。

**Spec:** [add-cctv-queue-detection D5、D7、D11](../../../openspec/changes/archive/2026-12-22-add-cctv-queue-detection/design.md)

## Global Constraints

- 維持每個途中號誌節點 20 秒，起終點不計，不合併節點、不套用密度係數。
- 不改 queue.event、模型、實拍開關或 LLM 白名單。實拍只做離線選點與校準。
- 承接已確認的方案：逐步實作，完成後獨立 review、直接修復、推送 develop；不提交其他未完成改動。

## Review Focus

- 即使已消散，8 輛仍是繁重；1 輛未清空不能當作稀少。
- 首輪無實測週期仍有預設加時，同 edge 只取最大秒數，斷線時遞補。
- VD 在查詢途中刷新不得改寫同一回應中任何一項時間。
- 繞過原路線不能重複計費，原路線的普通車流仍可查看。
- 舊回應無明細不捏造時間，30 秒不能進位成 1 分鐘。

---

### 1. 車流與路由

- [x] 在 `backend/multiagent-service/tests/test_queue_overlay.py` 先測 0、1、2、7、8 輛、首次及連續未消化、週期缺值、同向共用與撤銷；`tests/test_routing_queue.py` 測改道、零值與查詢一致性。先跑 `uv run pytest tests/test_queue_overlay.py tests/test_routing_queue.py` 確認新斷言失敗。
- [x] 在 `src/agents/queue_event.py` 衍生 `traffic_level`（light/moderate/heavy 或 null），由 `queue_overlay.py` 套 0、0.25、1 倍週期，120 秒時應為 0、30、120 秒。`routing.py` 與 `src/mcp_servers/routing_tool.py` 加上 `time_breakdown`（driving_seconds、signal_count、signal_seconds、queue_seconds）及攝影機級別。
- [x] 重跑上述測試，確認 40 秒行駛、1 個途中號誌與普通車流合計 90 秒，提交路由與契約。

### 2. 路線結果與地圖

- [x] 在 `backend/main-service/src/test/kotlin/com/potato/mainservice/kafka/RouteDtosTest.kt` 及 `frontend/src/{components,lib}` 對應測試先驗證 route/chat 來回、分頁、30 秒、原路線與斷線，確認舊介面不滿足。
- [x] 更新 `backend/main-service/src/main/kotlin/com/potato/mainservice/kafka/RouteDtos.kt`、`frontend/src/types/api.ts` 保留舊版缺欄；`lib/queueOverlay.ts`、`components/{MapView,QueueDetailPanel,RouteSummary}.tsx` 顯示車流與各項明細。以 8 × 20 秒、零加時及半分鐘加時檢查。
- [x] 各自執行 `.\gradlew.bat test`、`npm test`、`npm run build`、`npm run lint`，提交相容介面與顯示。

### 3. 驗收

- [x] 以隔離路網比對原 Demo 起訖、三級加時與撤銷；白天觀測僅記錄有證據的候選值，不拿合成結果充當實拍。
- [x] 同步驗收紀錄與 tasks，執行 `openspec validate add-cctv-queue-detection --strict`、乾淨快照回歸和獨立審查；修正後驗證遠端 develop。

### 驗收結果

- [實際路網與三級回應](../../../references/cctv-queue-acceptance.md#三級加時與號誌明細)：兩組起訖的六個結果都與獨立 Dijkstra 計算相符。
- 審查後修正同鏡頭多路段貢獻、秒數精度與錄影時間戳跳變。複審未發現剩餘阻斷問題。
- 乾淨版本共 817 項測試通過（CCTV 260、路線服務 403 + 38、Kotlin 43、前端 73）；前端建置、lint 和 16 項 OpenSpec 嚴格驗證通過。
- [白天場勘](../../../references/cctv-daylight-calibration.md)只有離線候選值；未啟用正式攝影機，8 項需現場資料的任務保留未勾選。
