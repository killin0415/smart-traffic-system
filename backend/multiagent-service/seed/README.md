# Seed data shipped with the service

## taipei_speed_cameras.csv

- Source: 臺北市資料大平臺 (data.taipei), dataset 「臺北市固定測速照相地點表」.
- Released under Taiwan's Open Government Data License (政府資料開放授權條款),
  which allows redistribution with attribution.
- 143 cameras. Columns used: 緯度, 經度, 速限-速度限制, 拍攝方向, 設置地點, 設置路段.
- Loaded by `src/db/speed_camera.py` at service start when the `speed_camera`
  table is empty. A graph rebuild empties that table, so the next start
  re-snaps the cameras to the new edges.
- To update: download the current CSV from data.taipei, replace this file
  (UTF-8, header row unchanged), empty the table (`TRUNCATE speed_camera;`)
  and restart multiagent-service. The service logs an error if fewer than
  `SPEED_CAMERA_MIN_ROWS` (default 100) cameras attach to the road network.
