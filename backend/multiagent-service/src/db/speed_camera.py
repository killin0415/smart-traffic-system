"""
Speed camera static data: CSV parsing + PostGIS snap-to-edge + DB seeding.

Input CSV: `seed/taipei_speed_cameras.csv` (shipped with the service; see
`seed/README.md` for the source), from the data.taipei dataset
"臺北市固定測速照相地點表". Override the path with SPEED_CAMERA_CSV.

Columns used: 緯度 (latitude), 經度 (longitude), 速限 (speed limit km/h),
拍攝方向 (direction of travel enforced), 設置地點 (address), 設置路段 (road).

Snapping is direction-aware. Every edge is one direction of travel, so a
camera is stored once per enforced heading, each row on the closest edge
whose travel direction matches that heading. "北向南" yields one row,
"東西雙向" two. Candidates must lie within MAX_SNAP_DISTANCE_M, and an edge
named like the camera's road wins over a closer cross street. A two-way camera
whose axis can't be read ("上下山雙向") is stored on the nearest edge and on
that edge's reverse twin.
"""

from __future__ import annotations

import csv
import logging
import os
import re
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from src.db.models import SpeedCamera

logger = logging.getLogger(__name__)

# backend/multiagent-service in a checkout, /app in the image.
_SERVICE_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CSV_PATH = Path(
    os.getenv("SPEED_CAMERA_CSV", str(_SERVICE_ROOT / "seed" / "taipei_speed_cameras.csv"))
)

# data.taipei urban default if 速限 column is missing/blank.
DEFAULT_SPEED_LIMIT_KMH = 50
MAX_SNAP_DISTANCE_M = float(os.getenv("SPEED_CAMERA_MAX_SNAP_M", "50"))
# Fewer cameras than this after seeding means the data is missing or broken.
MIN_EXPECTED_CAMERAS = int(os.getenv("SPEED_CAMERA_MIN_ROWS", "100"))

_LAT_KEYS = ("緯度",)
_LNG_KEYS = ("經度",)
_SPEED_LIMIT_KEYS = ("速限", "速限-速度限制")
_DIRECTION_KEYS = ("拍攝方向",)
_ADDRESS_KEYS = ("設置地點",)
_ROAD_KEYS = ("設置路段",)

_CARDINAL_DEG = {"北": 0.0, "東": 90.0, "南": 180.0, "西": 270.0}
_DIGITS = str.maketrans("0123456789", "〇一二三四五六七八九")


@dataclass
class ParsedCamera:
    latitude: float
    longitude: float
    direction: str
    speed_limit: int
    address: str
    road: str = ""


@dataclass
class SnapResult:
    edge_id: int
    source_node_id: int
    target_node_id: int


def _pick(row: dict, keys: tuple[str, ...]) -> str:
    for k in keys:
        if k in row and row[k] not in (None, ""):
            return str(row[k]).strip()
    return ""


def _speed_limit(raw: str) -> int:
    """First number in the cell ("50", "50(往北)\\n60(往南)"); default otherwise."""
    m = re.search(r"\d+", raw or "")
    value = int(m.group()) if m else 0
    return value if value > 0 else DEFAULT_SPEED_LIMIT_KMH


def camera_headings(direction: str) -> tuple[list[float | None], bool]:
    """Travel headings (degrees from north) a camera enforces.

    Returns (headings, include_reverse). A None heading means "any
    direction: nearest edge". include_reverse asks for the nearest edge's
    reverse twin as well (two-way camera, axis unknown).
    """
    d = (direction or "").strip()
    m = re.search(r"([東西南北])[向往]([東西南北])", d)
    if m and m.group(1) != m.group(2):
        return [_CARDINAL_DEG[m.group(2)]], False
    m = re.search(r"([東西南北])([東西南北])雙向", d)
    if m and m.group(1) != m.group(2):
        return [_CARDINAL_DEG[m.group(1)], _CARDINAL_DEG[m.group(2)]], False
    m = re.search(r"往([東西南北])", d)
    if m:
        return [_CARDINAL_DEG[m.group(1)]], False
    return [None], "雙向" in d


def road_match_keys(road: str) -> tuple[str | None, str | None]:
    """(exact, prefix) patterns for matching OSM road names.

    The CSV writes sections with digits ("承德路3段"), OSM with numerals
    ("承德路三段"); 臺/台 are folded to 台.
    """
    road = (road or "").strip().replace("臺", "台").translate(_DIGITS)
    if not road:
        return None, None
    base = re.sub(r"[一二三四五六七八九〇十]+段$", "", road)
    return road, (base + "%") if base else None


def parse_speed_cameras(csv_path: Path | None = None) -> list[ParsedCamera]:
    """Load all rows from the data.taipei speed-camera CSV.

    Skips rows whose lat/lng can't be parsed; everything else passes through.
    """
    path = csv_path or DEFAULT_CSV_PATH
    if not path.exists():
        logger.error(
            "speed camera CSV not found at %s; routes will report no speed cameras", path
        )
        return []

    cameras: list[ParsedCamera] = []
    with open(path, encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            try:
                lat = float(_pick(row, _LAT_KEYS))
                lng = float(_pick(row, _LNG_KEYS))
            except (TypeError, ValueError):
                continue

            cameras.append(
                ParsedCamera(
                    latitude=lat,
                    longitude=lng,
                    direction=_pick(row, _DIRECTION_KEYS),
                    speed_limit=_speed_limit(_pick(row, _SPEED_LIMIT_KEYS)),
                    address=_pick(row, _ADDRESS_KEYS),
                    road=_pick(row, _ROAD_KEYS),
                )
            )
    logger.info("parse_speed_cameras: %d cameras from %s", len(cameras), path)
    return cameras


# Closest edge within :max_m of the camera, optionally restricted to edges
# whose local travel direction (around the camera's projection onto the
# edge) is within 90° of :heading. Name matches rank first.
_SNAP_SQL = text(
    """
    WITH c AS (
        SELECT ST_SetSRID(ST_MakePoint(:lng, :lat), 4326) AS pt
    )
    SELECT te.id, te.source_node_id, te.target_node_id
    FROM traffic_edge te, c,
         LATERAL (SELECT ST_LineLocatePoint(te.geom, c.pt) AS f) loc
    WHERE te.geom && ST_Expand(c.pt, :expand_deg)
      AND ST_DWithin(te.geom::geography, c.pt::geography, :max_m)
      AND (
          CAST(:heading AS double precision) IS NULL
          OR abs(mod(CAST(degrees(ST_Azimuth(
                 ST_LineInterpolatePoint(te.geom, GREATEST(loc.f - 0.02, 0))::geography,
                 ST_LineInterpolatePoint(te.geom, LEAST(loc.f + 0.02, 1))::geography
             )) - CAST(:heading AS double precision) + 540 AS numeric), 360) - 180) < 90
      )
    ORDER BY
        CASE
            WHEN replace(te.road_name, '臺', '台') = CAST(:road_exact AS text) THEN 2
            WHEN replace(te.road_name, '臺', '台') LIKE CAST(:road_prefix AS text) THEN 1
            ELSE 0
        END DESC,
        ST_Distance(te.geom::geography, c.pt::geography)
    LIMIT 1
    """
)

_REVERSE_EDGE_SQL = text(
    """
    SELECT id FROM traffic_edge
    WHERE source_node_id = :target AND target_node_id = :source
    ORDER BY length_km
    LIMIT 1
    """
)


async def snap_camera_to_edge(
    session: AsyncSession,
    cam: ParsedCamera,
    heading: float | None = None,
) -> SnapResult | None:
    """Closest suitable edge for this camera and heading, or None."""
    exact, prefix = road_match_keys(cam.road)
    row = (
        await session.execute(
            _SNAP_SQL,
            {
                "lat": cam.latitude,
                "lng": cam.longitude,
                "heading": heading,
                "max_m": MAX_SNAP_DISTANCE_M,
                "expand_deg": MAX_SNAP_DISTANCE_M / 60000.0,
                "road_exact": exact,
                "road_prefix": prefix,
            },
        )
    ).first()
    if row is None:
        return None
    return SnapResult(int(row.id), int(row.source_node_id), int(row.target_node_id))


async def reverse_edge_id(session: AsyncSession, snap: SnapResult) -> int | None:
    row = (
        await session.execute(
            _REVERSE_EDGE_SQL,
            {"source": snap.source_node_id, "target": snap.target_node_id},
        )
    ).first()
    return int(row.id) if row else None


async def edges_for_camera(session: AsyncSession, cam: ParsedCamera) -> list[int]:
    """Edge ids this camera applies to, one per enforced heading."""
    headings, include_reverse = camera_headings(cam.direction)
    edge_ids: list[int] = []
    for heading in headings:
        snap = await snap_camera_to_edge(session, cam, heading)
        if snap is None:
            continue
        candidates = [snap.edge_id]
        if include_reverse:
            twin = await reverse_edge_id(session, snap)
            if twin is not None:
                candidates.append(twin)
        for eid in candidates:
            if eid not in edge_ids:
                edge_ids.append(eid)
    return edge_ids


_status: dict = {"cameras": None, "rows": None, "ok": None}


def speed_camera_status() -> dict:
    """Seeded camera count vs. MIN_EXPECTED_CAMERAS, for /health."""
    return dict(_status, min_expected=MIN_EXPECTED_CAMERAS)


def _record_status(cameras: int, rows: int) -> None:
    ok = cameras >= MIN_EXPECTED_CAMERAS
    _status.update(cameras=cameras, rows=rows, ok=ok)
    if not ok:
        logger.error(
            "speed_camera has %d cameras (< %d expected); speed camera warnings are "
            "incomplete. Check %s and re-seed (empty the table and restart).",
            cameras, MIN_EXPECTED_CAMERAS, DEFAULT_CSV_PATH,
        )


async def seed_speed_cameras(session: AsyncSession, csv_path: Path | None = None) -> None:
    """Seed the speed_camera table from the CSV if empty.

    A graph rebuild empties the table (TRUNCATE ... CASCADE), so the next
    start re-seeds against the new edges. Graceful no-op when the CSV is
    missing or the road network hasn't been built yet; both are logged as
    errors and reported through speed_camera_status().
    """
    count = (await session.execute(select(func.count()).select_from(SpeedCamera))).scalar_one()
    if count > 0:
        cameras = (
            await session.execute(
                text("SELECT count(DISTINCT (latitude, longitude)) FROM speed_camera")
            )
        ).scalar_one()
        logger.info("speed_camera 已有 %d 筆資料（%d 支相機），跳過 seed", count, cameras)
        _record_status(int(cameras), int(count))
        return

    cameras = parse_speed_cameras(csv_path)
    if not cameras:
        _record_status(0, 0)
        return

    edge_count = (
        await session.execute(text("SELECT COUNT(*) FROM traffic_edge"))
    ).scalar_one()
    if not edge_count:
        logger.warning("traffic_edge is empty — skipping speed camera seed")
        _record_status(0, 0)
        return

    objs = []
    unsnapped = 0
    for cam in cameras:
        edge_ids = await edges_for_camera(session, cam)
        if not edge_ids:
            unsnapped += 1
            continue
        for eid in edge_ids:
            objs.append(
                SpeedCamera(
                    latitude=cam.latitude,
                    longitude=cam.longitude,
                    direction=cam.direction or None,
                    speed_limit=cam.speed_limit,
                    address=cam.address or None,
                    nearest_edge_id=eid,
                )
            )
    session.add_all(objs)
    await session.commit()
    attached = len(cameras) - unsnapped
    logger.info(
        "speed_camera seed 完成：%d 支相機、%d 筆（每個方向一筆）；%d 支在 %.0f m 內找不到同向道路",
        attached, len(objs), unsnapped, MAX_SNAP_DISTANCE_M,
    )
    _record_status(attached, len(objs))
