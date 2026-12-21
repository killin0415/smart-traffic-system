# 回堵權重：相依 change 最後歸檔時再核對

本 change 與 `enforce-car-routing-restrictions` 已於 2026-12-22 歸檔，另外兩個相依 change 尚未歸檔。現行 `openspec/specs/astar-routing` 的「動態 weight 更新」
仍描述舊的 congestion factor，`weight-provider` 主規格也還沒建立。
`taipei-opendata-rebuild`、`tune-eta-signal-density` 可能用不同順序歸檔；
最後一個歸檔者請檢查以下未勾選的項目，不要直接以較早的
整段 delta 蓋過其他規則。

- [ ] 將 [開放資料重建的 A*](../../taipei-opendata-rebuild/specs/astar-routing/spec.md)
  「動態 weight 更新」及 [weight-provider](../../taipei-opendata-rebuild/specs/weight-provider/spec.md)
  「套用 weight 到 in-memory graph」對齊：`length_km / max(speed_kmh, 5)`
  為內層 provider 的基礎行駛時間（小時），並非有回堵時的最終 graph 權重。
- [ ] 若 [號誌密度調整](../../tune-eta-signal-density/specs/astar-routing/spec.md)
  已生效，保留其路段倍率與道路類別豁免規則。倍率只乘在基礎行駛時間，
  不乘在 CCTV 加成上；尚未生效時不可在此 change 偷加倍率。路徑內部節點的
  號誌停等與 A* 共用每節點 20 秒的預設值，不能再算入攝影機延遲。
- [ ] 依 [回堵加成](specs/queue-aware-routing/spec.md)，每條路段的實際權重為
  內層算出的完整基礎權重，加該路段所有有效鏡頭的最大延遲。依最近一次轉綠的
  原車列與連續未消散次數分三級（0、¼、1 週期），不能只看 `congested`。
  同值取 ID 字典序最小者，無有效鏡頭時加零。VD 重建後重套一次，事件、
  離線或過期時同步更新正反向 adjacency。再次執行 `test_queue_overlay.py`
  和 `test_routing_queue.py`，確認未重複累加，且比較路徑仍共用成本模型。

- [x] （2026-12-22 已核對）[汽車禁轉規則](../2026-12-22-enforce-car-routing-restrictions/specs/astar-routing/spec.md)
  與開放資料重建、號誌密度調整都修改 `astar-routing`。保留依來向搜尋、起訖點投影到
  道路幾何，以及「實際重訪進口每次各收一次，同次多鏡頭只收最大值」，並確認與本 change
  的 `queue_delay_min` 說法相同；起點或終點在進入路段中途時，未抵達進口就不加時。

若相關 change 已移至 archive，請依 change 名稱在 `openspec/changes/archive/`
尋找同名 spec，並以當時已合併的主規格為準。
