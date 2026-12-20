## ADDED Requirements

### Requirement: 全區小客車轉向稽核
系統 SHALL 處理整個服務範圍內所有 OSM restriction 關係，按一般小客車及明示例外判斷，逐一保留來源、適用條件、處置與原因，不能以示範清單代替。

#### Scenario: 例外與車種
- **WHEN** 有一般禁令、bus 例外、motorcar 例外、僅限 hgv 或具車種專用 restriction
- **THEN** SHALL 執行對小客車生效的最具體規則，不因公車例外放行小客車，不把僅限其他車種的禁令套給小客車

#### Scenario: 全圖逐筆核帳
- **WHEN** 完成解析
- **THEN** 裁切 PBF 過濾前獨立枚舉的來源 ID 集合 SHALL 等於精確套用、保守處置、不適用小客車及圖上無可觸發動作的互斥聯集
- **AND** 缺件或無法判定的可觸發動作 SHALL 受保守保護，並可追至原因；未核帳、重複計入或未保護的可觸發資料 SHALL 阻止發佈

### Requirement: 有方向的禁止與限定
系統 SHALL 依 from、via、to 的實際拓撲處理 no_left_turn、no_right_turn、no_straight_on、no_u_turn、no_entry、no_exit 和 only_*，涵蓋節點及連續多個 via way。

#### Scenario: 只對指定來向禁轉
- **WHEN** 東向左轉禁行且北向直行未受禁
- **THEN** SHALL 禁止前者但允許後者使用同一出口；同 way 禁迴轉 SHALL 不禁止同向直行

#### Scenario: 多段限定與重疊前綴
- **WHEN** 指定來向需沿多段 via 前進，中間有支路或另有重疊禁令
- **THEN** only 限定 SHALL 不容許提早轉出，no 禁令 SHALL 僅封鎖完整禁止動作，且重疊規則不得互相清掉
- **AND** only 必經的道路不可供汽車使用時 SHALL 不放行其他出口

### Requirement: 臺北時段與通行資格
系統 SHALL 以一次請求的臺北當地時刻判斷分時道路與轉向，支援條件覆寫、舊式時段、星期及跨午夜；無法可靠解釋時不得推定可通行。

#### Scenario: 時段邊界
- **WHEN** 規則有多段時間窗或跨夜
- **THEN** SHALL 採開始含、結束不含，跨夜沿用開始日星期；所有備選與對照共用決策時刻，未知假日或條件不得用以解除禁令

#### Scenario: 有方向的汽車可行路段
- **WHEN** 原始資料含一般巷道、單行、反向單行、車種或方向覆寫、圓環、阻車設施以及私人與專用途徑
- **THEN** SHALL 依最具體汽車通行標籤及實際方向決定可用路段，普通可通行 alley 保留；不得經由緊急、私人、限用途的車道出入口或停車場內通道穿越
