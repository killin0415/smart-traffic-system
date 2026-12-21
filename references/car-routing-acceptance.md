# 臺北小客車路網：轉向驗收與升級

2026-12-20，隔離測試資料庫。**範圍是下列 OSM 版本內可判讀的小客車規則**，不是保證所有現場標誌、施工封路或臨時管制都有建檔。車程是模型估計，不是 Google 的預測或實測行車時間。

## 資料與全圖稽核

- 圖資：[© OpenStreetMap contributors，ODbL](https://www.openstreetmap.org/copyright)，[Geofabrik 臺灣 2026-12-19 PBF](https://download.geofabrik.de/asia/taiwan/taiwan-261219.osm.pbf)，標頭時間 2026-12-19T21:20:56Z。
  SHA-256：`22e663edd55d6ed4afe535c70df7eb8e237ac9ce9023815600aafd0c83aa0a2b`。
  匯入框為西南 121.45,24.96、東北 121.67,25.21；`complete_ways` 保留跨界道路，非市界裁切。
- 使用 [restriction 成員語義](https://wiki.openstreetmap.org/wiki/Relation:restriction)、[通行資格](https://wiki.openstreetmap.org/wiki/Key:access)與[條件式限制](https://wiki.openstreetmap.org/wiki/Conditional_restrictions)。
  以原始 OSM 節點相接，不把高架和地面相近的點合併。圖有 64,645 個節點、149,846 個有向路段、9,323 個號誌節點、726 個 VD 站，全部 VD 已配對道路類別。
- 從過濾前的區域 PBF 另列出所有 restriction。逐筆比對 ID、標籤與有序成員，**1,582 筆相符，沒有缺號或重複**。這是關係數，不是路口數。逐筆用 DB 的有向鄰接和 OSM ID 重列可行動作，包含 1,382 筆拓撲完整、17 筆成員不標準的關係；另核對 48 筆缺件或斷接有保守隔離、113 筆無可觸發禁令、22 筆車種或例外不適用。
- 處置互斥：1,327 筆精確、120 筆保守、22 筆不適用一般小客車、113 筆在本圖無可禁止的動作。保守項包含 55 筆時段不確定、17 筆成員格式不標準（其中 1 筆也有時段疑義）、48 筆缺件或斷接。無動作項包括圖外或車種不可用的道路、方向不符、只有允許的出口等；沒有當成成功禁轉。
- 方向限制編成 1,739 條禁止序列，另有 2,963 組阻車設施轉移及 299 條有時段判斷的有向路段。最長的轉向序列跨 9 個路段。每次規劃凍結臺北當下的規則，並非預測到達每一個路口的時間；沒有未來出發時間參數。假日、特殊條件不明時不放寬；能辨認時段的仍遵守時段邊界。保守隔離可能使部分合法行程繞遠或無解。
- 從週一到週日逐分鐘掃描 10,080 個時點，共核對 44,827,560 次當下生效的相異序列（含阻車設施），並核對 1,968,180 次禁令已解除且沒有其他禁令重疊的序列；另以明列序列的全圖 Dijkstra，不使用 A* 的啟發式、範圍框或狀態機，核對下列行程。驗收使用獨立的每週分鐘表比對來源車種、時段、有效及已失效禁令和 299 條分時道路的狀態；若新圖出現未涵蓋的時段語法，須重新核對。

除明示的小客車、單行與用途限制外，僅標在路名的機車道、巴士或計程車專用道、停車場出入口，以及明確供洗車、加油、步行等用途的服務道也排除。沒有汽車通行證據的機車、公車或緊急車輛指定服務道及不明阻車設施採保守處理。一般巷道仍可用。不以車道箭頭、轉彎角度或街名推斷另一筆禁轉。路段中間的號誌若不在已有端點 30 m 判定範圍內，會保留該號誌節點。

一般小客車的建模假設為寬 1.8 m、高 1.6 m、長 4.5 m、重量 1.8 t、額定總重 2.0 t。這不是法定門檻，也不保證個別實車能通過。依圖資的[寬度](https://wiki.openstreetmap.org/wiki/Key:width)、[限寬](https://wiki.openstreetmap.org/wiki/Key:maxwidth)、[限高](https://wiki.openstreetmap.org/wiki/Key:maxheight)、[限長](https://wiki.openstreetmap.org/wiki/Key:maxlength)與[限重](https://wiki.openstreetmap.org/wiki/Key:maxweight)排除明顯不合的路或阻車設施。回歸樣本包含景平路與林森北路的 1 m 巷道、北安路與明水路間的洗車道。對非標準的 `motorcar=yes|yes|no`，只在單向、有明示可通行車道、欄數與車道配置相符時接受混合值；不會因自行車專用的一線就把整段敦化北路封掉，也不把 `|||no` 當成明示通行。

逐筆查核（範例為忠孝東路四段東向往大安路一段的[禁左 7385091](https://www.openstreetmap.org/relation/7385091)）：

```sql
SELECT r->'id' AS osm_relation, r->'members' AS members, r->'tags' AS tags,
       r->>'status' AS status, r->>'reason' AS reason, r->'bans' AS forbidden
FROM verified_car_policy, LATERAL jsonb_array_elements(rules->'relations') r
WHERE r->>'id' = '7385091'; -- 改成 r->>'status' = 'guarded' 可列出保守項目
```

此版禁止有向路段 **82836 → 113948**，不封鎖其他來向直行的 113948。路段 ID 只對這一版圖有效。另將起訖都放在進出路段中間重測，忠孝東路往大安路、環河南路往桂林路（13549963 的第二個來向）、敦化南路往忠孝東路（7512765 的缺件分支）都避開禁左並繞行；同一敦化南路來向直行仍可走 76526 → 113972。

## Demo 與 ETA

沿用[原 Demo](cctv-queue-acceptance.md#三級加時與號誌明細)座標：
`25.038015993183567,121.54372215270996` → `25.042992848143893,121.54998779296875`。
驗收固定 2026-12-21（週一）臺北 09:00，無即時 VD，使用原有道路速限與校準係數。起點在仁愛路三段**向西**，距指定點約 0.36 m；終點在敦化南路一段 **177 巷內**，距指定點約 6.3 m。首選經仁愛路三段 123 巷、大安路一段北向直行、敦化南路一段 190 巷、187 巷、161 巷再進 177 巷。路口左轉禁令未被繞過。

沒有 CCTV 加時時為 **1.635 km，行駛 404.489 秒 + 10 × 20 秒 = 604.489 秒（10.07 分鐘）**。
`path`、`coordinates` 與 `edges` 保留真實資料庫錨點與路段；繪圖和聊天起訖用裁切後的 `polyline`。
以下是首選的途中號誌，每次通過一個節點加 20 秒；起訖不加，近鄰點不合併，不代表每次必碰上紅燈。

| 順序 | 進入路段 ID、路名 | 節點位置（緯度、經度） | 累計秒 |
|---:|---|---|---:|
| 1 | 136714 仁愛路三段 | 25.0380224, 121.5436291 | 20 |
| 2 | 132657 仁愛路三段 | 25.0380353, 121.5434733 | 40 |
| 3 | 3438 仁愛路三段123巷13弄 | 25.0398213, 121.5436858 | 60 |
| 4 | 3440 仁愛路三段123巷13弄 | 25.0398186, 121.5438038 | 80 |
| 5 | 47999 大安路一段 | 25.0415216, 121.5461208 | 100 |
| 6 | 113948 大安路一段 | 25.0416532, 121.5461604 | 120 |
| 7 | 56072 敦化南路一段190巷 | 25.0426119, 121.5486299 | 140 |
| 8 | 76522 敦化南路一段187巷 | 25.0426090, 121.5488706 | 160 |
| 9 | 145811 敦化南路一段187巷 | 25.0426043, 121.5491257 | 180 |
| 10 | 145812 敦化南路一段 | 25.0435316, 121.5491302 | 200 |

**CCTV 只在隔離測試重播，未啟用實拍。** 在第 2 個路口以西向 275.22°、週期 120 秒、轉綠時 1／4／8 輛且均已清空的事件重算：

| 原車列 | 該方向加時 | 原路含加時 | A* 選擇 |
|---|---:|---:|---|
| 1 輛 | 0 秒 | 10.07 分 | 原路 |
| 4 輛 | 30 秒 | 10.57 分 | 原路 |
| 8 輛 | 120 秒 | 12.07 分 | 改走復興南路一段、東豐街，1.739 km、11.42 分 |

重度改道路線為行駛 365.303 秒、16 個途中號誌 320 秒、CCTV 0 秒。120 秒留在原路對照，不再加到改道路線。實際重訪同一進口才再次收費。舊測試點 T000262 在復興南路，不一定在新首選上，不能拿它驗證本表。同向多鏡頭取最大加時，不累加。

另在隔離 Compose 將事件送進 `queue.event`，透過 nginx 對 `/api/v1/route` 發出請求，經 main-service 與 Kafka 取得的三種回應與上表相同。送出離線事件後重查，CCTV 加時歸零，首選回到 10.07 分鐘。

另測市民大道一段至廣州街、信義路五段至松山路、南京東路三段至堤頂大道二段、家驊橋至南港路三段，首選未四捨五入成本均與全圖 Dijkstra 相符，並檢查了所有備選和 CCTV 對照。士林樣本的進入道路有閘門（OSM node 4003597520），兩者都回報無合法路徑，沒有改吸附到其他路。另測同一路段兩個投影點只回傳一條 82 m 直達路線，沒有駛過終點再迴轉的假備選。隔離機單次載入約 4–5 秒，以上測量並非效能保證。

## 部署、升級與回滾

**舊環境先別執行 `down`、`up` 或重建 DB 容器。** 舊版把 `postgres_data` 掛在 `/var/lib/postgresql/data`，但本專案的 TimescaleDB HA 映像實際使用 `/home/postgres/pgdata/data`。只備份舊 volume 可能根本沒有資料。新版改掛 `timescale_pgdata`，不會自動搬移舊容器內的歷史紀錄。全新安裝可跳到「啟動」。

### 換卷前的備份與還原

1. 先停寫入與使用舊路段 ID 的服務，留著舊 DB。確認容器、`SHOW data_directory` 和實際掛點。如果舊容器有要保留的資料，使用尚在運行的原容器匯出完整資料庫，存到 repo 外，勿覆蓋舊備份。下例為預設 DB 名稱；每一步都先檢查成功再繼續。

   ```powershell
   docker exec traffic_db pg_dump -U admin -d traffic_data -Fc -f /tmp/traffic-before-car.dump
   docker cp traffic_db:/tmp/traffic-before-car.dump "$HOME/traffic-before-car.dump"
   ```

2. 用**相同 PostgreSQL、TimescaleDB 及 PostGIS 版本**的獨立容器和新卷試還原；新卷掛在實際 PGDATA，不先跑專案 init SQL。下例假設 `traffic_restore` 只有新建的空白 `traffic_data`，並已建立同名角色。依 [TimescaleDB 完整備份與還原程序](https://www.tigerdata.com/docs/deploy/self-hosted/backup-and-restore/logical-backup)，不要用平行還原。

   ```powershell
   docker cp "$HOME/traffic-before-car.dump" traffic_restore:/tmp/traffic-before-car.dump
   docker exec traffic_restore psql -U admin -d traffic_data -v ON_ERROR_STOP=1 -c "CREATE EXTENSION IF NOT EXISTS timescaledb; SELECT timescaledb_pre_restore();"
   docker exec traffic_restore pg_restore -U admin -d traffic_data --exit-on-error /tmp/traffic-before-car.dump
   docker exec traffic_restore psql -U admin -d traffic_data -v ON_ERROR_STOP=1 -c "SELECT timescaledb_post_restore();"
   ```

3. 核對測速相機、VD 與停車歷史資料、延伸模組、筆數及抽樣值。試還原成功後，正常停止試還原容器，確保同一份 PGDATA 不會被兩個 DB 同時開啟。讓 Compose 的 `timescale_pgdata` 使用驗證過的卷（例如以 Compose override 設 `external: true` 和實際的 `name`，後續命令一律帶上同一份 override），確認掛載來源再切換。未驗證前保留舊容器、卷與備份；不要以 `down -v` 升級。舊容器已用正確掛點者仍須備份，但不必換卷。

### 啟動

- 在 repo 根目錄準備 `.env`，停止舊應用。先啟動 DB，再發布圖，確認 data-init 成功才開新版服務。避免舊服務用舊 ID 查新圖。

  ```sh
  docker compose -f infra/docker-compose.yml --env-file .env up -d timescaledb
  docker compose -f infra/docker-compose.yml --env-file .env run --rm --build data-init
  docker compose -f infra/docker-compose.yml --env-file .env up -d --build
  ```

- 預設可離線還原內附圖。重用前核對來源、建圖配方及內容，不只比較筆數。完整重建若取得較新的 VD 站資料，下次啟動驗證其自身指紋，不會為符合舊快照站數而回退。不要用 `scripts/seed_vd_static.py` 單獨覆寫正式圖；該舊 CLI 會拒絕已套用汽車圖 schema 的 DB。匯入、VD 配對、規則及測速相機重配在同一交易；服務啟動另核對編譯器、範圍、來源選擇與非空清單。失敗時先查 data-init 日誌，不得以無規則路線備援。回滾時一併還原 DB 備份、舊版應用與對應快照。
- 想強制重建，在上方 `run` 的 `data-init` 前加 `-e FORCE_REBUILD=1`；需要能下載 VD。預設重用 `/data/osm/taiwan-latest.osm.pbf`，快取檔 SHA 與快照不同則重建。自訂來源或區域時，將 `PBF_URL`、`BBOX=西,南,東,北` **固定在同一份 .env 或持續匯出的環境變數**，不可只用單次 `run -e`。URL 分開快取，同 URL 要換資料請先更新對應快取或改用具日期的 URL。所有區域都要求非空 restriction 清單；此系統不支援無規則來源。
- 要重新匯出，先在 shell 匯出與 Compose 一致的 `PBF_URL` 與 `BBOX`（留空則用預設值），在根目錄執行 `bash infra/data-init/export-snapshot.sh`，成對提交 dump、meta。舊 `import_taipei_osm.sh`、`build_graph_from_osm.sql` 僅供舊表或測試，不產生正式規則。
- 隔離測試已驗證 FULL、FAST、舊圖升級、備份還原、換卷重建容器、自訂來源與區域重啟、竄改後復原。故意換來源、變更規則檔、破壞清單與表筆數或讓 FULL 在提交前失敗，均未覆寫原圖、VD 與相機。成功時保留原相機 ID 和歷史觀測，重新配對新路段。另以 727 站的驗證圖重啟，確認未被 726 站快照覆寫；只改一站配對而不改筆數也會使驗證失敗。

## 重現稽核

在獨立資料庫還原這一版快照，設定 `DATABASE_URL` 指向該測試庫。用上列同版 PBF 和 osmium 產生**過濾前**的關係清單，再從 `backend/multiagent-service` 執行：

```sh
osmium extract --bbox 121.45,24.96,121.67,25.21 --strategy complete_ways -o region.osm.pbf taiwan-261219.osm.pbf
osmium cat region.osm.pbf -t relation -o inventory.osm -f osm,add_metadata=false
uv run --all-extras python -m tests.audit_car_routing --inventory inventory.osm --week
```

沒有 XML 可省略 `--inventory inventory.osm`（不再證明原始分母）；省略 `--week` 則只測時段邊界抽樣。測試使用預設 20 秒與 1 倍週期，無需真實鏡頭、LLM 或線上導航服務。
