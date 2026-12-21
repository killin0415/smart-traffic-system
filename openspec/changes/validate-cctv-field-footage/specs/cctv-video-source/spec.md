## ADDED Requirements

### Requirement: 正式攝影機啟用條件
納入版控的 `backend/cctv-service/config/cameras.json` SHALL 只包含同時符合以下條件的攝影機，沒有符合者時 SHALL 為空陣列：
- 現場校準完成，並有下列紀錄。
- 使用該攝影機設定的實拍評估結果為 PASS。
- 以同一份設定、標註與模型在隔離環境完成實拍 Demo 驗收。

清單中每支攝影機的 `replay_clips` SHALL 為空陣列，避免服務啟動後把舊影片當成目前路況循環加時。候選、評估與測試用的設定 SHALL 存放在其他檔案，以腳本的 `--cameras` 或隔離環境的掛載指定。

`references/cctv-daylight-calibration.md` SHALL 記錄每支啟用的攝影機：
- 尖峰與離峰各自的 `P`、該時段採用的 `C`、錄製日期與適用時段。兩個時段可採用不同的 `C`，各自 SHALL 符合 `0.75C < P ≤ 1.5C`。
- `P` 所用的片段。該片段的 sidecar SHALL 有 `capture_offsets_us` 且 `capture_time_estimated` 為 `false`，並且 `check_cctv_signal.py` 以該時段的 `--cycle-length-s` 執行時回傳 0。
- 停止線、車道多邊形與上游側參考點的核對結果，依據 SHALL 包含至少 3 輛、2 種以上車種的過線畫面。
- `check_cctv_approach.py` 列出的進入路段 ID、路名、末端方位角與長度，以及判斷它不是路口內短連接線的依據。

單段即時擷取 SHALL 只在紀錄中適用於 `cameras.json` 的 `cycle_length_s` 的時段啟動。

#### Scenario: 符合全部條件
- **WHEN** 一支攝影機的校準紀錄齊全、實拍評估為 PASS，且隔離環境的實拍 Demo 通過
- **THEN** 該攝影機加入 `config/cameras.json` 時 `replay_clips` SHALL 為空陣列，重建並啟動服務後 SHALL 保持 idle，直到操作者啟動來源

#### Scenario: 評估未達標
- **WHEN** 實拍評估為 FAIL，而模型與報告已納入版控
- **THEN** `config/cameras.json` SHALL 維持空陣列，路線 SHALL NOT 因該模型加時

#### Scenario: 只量到一個綠燈起點
- **WHEN** 某時段的所有片段都只看得到一個綠燈起點，或只能由不同片段的錄製時間推算間隔
- **THEN** SHALL 記錄為該時段未校準，SHALL NOT 以預設 120 秒代替實測值

#### Scenario: 片段沒有擷取時間
- **WHEN** 舊片量得到兩個綠燈起點，但 sidecar 沒有 `capture_offsets_us`
- **THEN** 該間隔 SHALL NOT 作為校準的 `P`，即使 `check_cctv_signal.py` 回傳 0

#### Scenario: 沒有合格的攝影機
- **WHEN** 查過的候選鏡頭都不符合校準條件
- **THEN** SHALL 記錄各鏡頭不採用的原因，`config/cameras.json` SHALL 維持空陣列
