## ADDED Requirements

### Requirement: 起訖點改接提示
路線資訊 SHALL 告訴使用者哪一端被改到最近可到達的道路，以及距離。

#### Scenario: 顯示改接提示
- **WHEN** `currentRoute.endpointAdjustments` 含有 `destination` 或 `origin`
- **THEN** SHALL 在路線資訊中為每一端顯示一則提示，說明該端無法直接開車到達、已改到最近可到達的道路，以及距離（公尺）

#### Scenario: 沒有改接
- **WHEN** `endpointAdjustments` 為空或缺少
- **THEN** SHALL NOT 顯示提示
