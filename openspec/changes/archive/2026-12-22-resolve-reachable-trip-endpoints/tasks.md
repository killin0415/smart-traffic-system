## 1. 起訖點改接

- [x] 1.1 在 `tests/test_road_snap.py` 先寫失敗測試：終點、起點或兩端在封閉區內時改接並回報距離；同一封閉區內移動、單行道無解、兩端都相通、破碎路網都不改接；禁行時段改變後重新計算
- [x] 1.2 `road_snap.py` 計算主要路網，`RoadIndex.nearest` 可限定道路集合
- [x] 1.3 `routing.py` 搜尋失敗後改接再搜尋；`RouteResponse` 新增 `endpoint_adjustments`
- [x] 1.4 以版控快照離線驗證：松山機場、西門町商圈（17:15）可規劃，其餘地點結果不變，並記錄失敗請求的耗時
  - 結果（168 筆：12 個地點 × 07:15 與 17:15 兩個時段 × 去回，加 120 筆隨機起訖）：原本有路線的 150 筆完全相同，原本無解的 18 筆全部可規劃。需要改接的請求最慢 1.33 秒，修改前同樣的請求回報無解約需 0.8–1.5 秒

## 2. 聊天先查地址

- [x] 2.1 `tests/test_geocoding.py`：`viewbox` 有給時送出 `viewbox` 與 `bounded=1`，沒給時不送
- [x] 2.2 `tests/test_chat_agent.py`：地名轉座標、使用者座標照用、查不到不規劃、缺參數不規劃、改接資訊有交給模型、工具參數不含經緯度
- [x] 2.3 實作 `geocoding.py` 與 `chat_agent.py`

## 3. 對外欄位與畫面

- [x] 3.1 main-service：`RouteDtosTest` 與 `RouteDtos.kt`
- [x] 3.2 frontend：`RouteSummary.test.tsx`、`types/api.ts`、`RouteSummary.tsx`

## 4. 驗證與文件

- [x] 4.1 multiagent、main-service、frontend 測試與型別檢查全部通過
- [x] 4.2 隔離環境實測：聊天「西門町到松山機場」、介面建議句、查不到的地名，以及地址座標直接規劃
  - 結果：「西門町到松山機場」9.4 公里、約 25 分，起點改接約 103 公尺、終點約 376 公尺，畫面與聊天都有說明；「我要從台北車站到忠孝復興」4.1 公里、約 13 分；不存在的飯店會請使用者提供更完整的地名；機場中心座標直接規劃也成功，改接 378 公尺
- [x] 4.3 更正 README、架構文件與素材包中的工具參數，以及「地址搜尋和地圖點選不受影響」的錯誤敘述
- [x] 4.4 `openspec validate --strict` 通過
