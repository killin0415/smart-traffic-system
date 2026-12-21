"""Integration tests (real TimescaleDB + PostGIS) for the data-source fixes:

  - parking: TWD97 -> WGS84 conversion, legacy-table upgrade, real insert
    counts, stale availability not offered (review #10)
  - speed cameras: direction-aware snapping, distance limit, road-name
    preference (review #15)
  - VD: same-key lanes merged before insert (review #16)

All fixture data is synthetic. Requires Docker.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterator

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool
from testcontainers.postgres import PostgresContainer

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

_REPO_ROOT = Path(__file__).resolve().parents[3]
_INIT_DB = _REPO_ROOT / "infra" / "init-db"
_IMAGE = "timescale/timescaledb-ha:pg14-all"

# Two-way road (one edge per direction), a closer cross street, and a dual
# carriageway (two one-way ways 12 m apart).
_NODES = {
    1: (25.0000, 121.6000), 2: (25.0020, 121.6000),     # 測試路一段 S / N
    3: (25.0010, 121.5990), 4: (25.0010, 121.6010),     # 橫街 W / E
    5: (25.0000, 121.6100), 6: (25.0020, 121.6100),     # west carriageway
    7: (25.0000, 121.61012), 8: (25.0020, 121.61012),   # east carriageway
}
_EDGES = [
    # id, src, tgt, name
    (1, 1, 2, "測試路一段"),   # northbound
    (2, 2, 1, "測試路一段"),   # southbound
    (3, 3, 4, "橫街"),
    (4, 4, 3, "橫街"),
    (5, 6, 5, "快速道路"),     # southbound, west carriageway
    (6, 7, 8, "快速道路"),     # northbound, east carriageway
]


@pytest.fixture(scope="module")
def event_loop() -> Iterator[asyncio.AbstractEventLoop]:
    loop = asyncio.new_event_loop()
    yield loop
    loop.close()


@pytest.fixture(scope="module")
def _pg() -> Iterator[PostgresContainer]:
    container = PostgresContainer(
        image=_IMAGE, username="admin", password="secret", dbname="traffic_data", driver=None,
    )
    container.start()
    try:
        yield container
    finally:
        container.stop()


def _statements(sql: str) -> list[str]:
    lines = [
        ln for ln in sql.splitlines()
        if ln.strip() and not ln.strip().startswith("--") and not ln.strip().startswith("\\")
    ]
    return [s.strip() for s in "\n".join(lines).split(";") if s.strip()]


@pytest_asyncio.fixture(scope="module")
async def db(_pg):
    url = _pg.get_connection_url(driver=None).replace("postgresql://", "postgresql+asyncpg://", 1)
    engine = create_async_engine(url, poolclass=NullPool)
    factory = sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with factory() as s:
        for name in ("00-extensions.sql", "02-road-network-tables.sql",
                     "03-vd-tables.sql", "04-parking-tables.sql"):
            for stmt in _statements((_INIT_DB / name).read_text(encoding="utf-8")):
                await s.execute(text(stmt))
        for nid, (lat, lng) in _NODES.items():
            await s.execute(
                text("INSERT INTO traffic_node (id, latitude, longitude, geom) "
                     "VALUES (:id, :lat, :lng, ST_SetSRID(ST_MakePoint(:lng, :lat), 4326))"),
                {"id": nid, "lat": lat, "lng": lng},
            )
        for eid, src, tgt, name in _EDGES:
            (slat, slng), (tlat, tlng) = _NODES[src], _NODES[tgt]
            await s.execute(
                text("INSERT INTO traffic_edge (id, source_node_id, target_node_id, road_name, "
                     "length_km, road_class, max_speed_kmh, geom) VALUES (:id, :s, :t, :name, "
                     "0.2, 'primary', 50, ST_SetSRID(ST_MakeLine(ST_MakePoint(:slng, :slat), "
                     "ST_MakePoint(:tlng, :tlat)), 4326))"),
                {"id": eid, "s": src, "t": tgt, "name": name,
                 "slat": slat, "slng": slng, "tlat": tlat, "tlng": tlng},
            )
        await s.commit()
    yield factory
    await engine.dispose()


# ---------- parking (#10) ----------


async def test_parking_upgrade_convert_insert_and_staleness(db):
    from src.agents import parking
    from src.agents.parking import ParkingLotRecord, ParkingReading
    from src.agents.routing import parking_data_fresh, query_parking_near_destination

    async with db() as s:
        # A volume created before source_id existed, holding one legacy row.
        await s.execute(text("DROP TABLE parking_lot"))
        await s.execute(text(
            "CREATE TABLE parking_lot (id INTEGER PRIMARY KEY, name VARCHAR(255), "
            "address VARCHAR(512), total_car INTEGER, total_motor INTEGER, "
            "latitude DOUBLE PRECISION NOT NULL, longitude DOUBLE PRECISION NOT NULL, "
            "geom geometry(Point, 4326))"
        ))
        await s.execute(text(
            "INSERT INTO parking_lot (id, latitude, longitude) VALUES (5, 25.0, 121.5)"
        ))
        await s.commit()

        await parking.ensure_parking_schema(s)
        await parking.ensure_parking_schema(s)  # idempotent

        # x = 250000 lies on TM2's central meridian (121°E); 1 km east of it
        # is ~0.00991° of longitude at 25°N.
        lots = [
            ParkingLotRecord("TPE9001", "甲", "測試路1號", 100, 0, 250000.0, 2766000.0),
            ParkingLotRecord("TPE9002", "乙", None, 50, 0, 251000.0, 2766000.0),
        ]
        assert await parking.upsert_parking_lots(s, lots) == 2
        assert await parking.upsert_parking_lots(s, lots) == 2  # upsert, no duplicates
        rows = (await s.execute(text(
            "SELECT source_id, id, latitude, longitude FROM parking_lot "
            "WHERE source_id IS NOT NULL ORDER BY source_id"
        ))).all()
        assert [r.source_id for r in rows] == ["TPE9001", "TPE9002"]
        assert all(r.id > 5 for r in rows)  # sequence starts above legacy ids
        assert rows[0].longitude == pytest.approx(121.0, abs=1e-6)
        assert 24.9 < rows[0].latitude < 25.1
        assert rows[1].longitude - rows[0].longitude == pytest.approx(0.00991, abs=1e-4)
        assert await parking.count_source_lots(s) == 2

        now = datetime.now(timezone.utc)
        week_old = now - timedelta(days=7)
        assert await parking.insert_parking_readings(s, [
            ParkingReading(week_old, "TPE9001", 31, None),
            ParkingReading(week_old, "TPE9002", 40, None),
            ParkingReading(week_old, "UNKNOWN", 99, None),
        ]) == 2
        # The same feed timestamp again inserts nothing.
        assert await parking.insert_parking_readings(s, [
            ParkingReading(week_old, "TPE9001", 31, None),
        ]) == 0

        lat, lng = rows[0].latitude, rows[0].longitude
        # Only week-old data: nothing is offered, and the status says why.
        assert await query_parking_near_destination(s, lat, lng, radius_km=2.0) == []
        assert await parking_data_fresh(s) is False

        await parking.insert_parking_readings(s, [
            ParkingReading(now - timedelta(minutes=3), "TPE9001", 12, None),
        ])
        found = await query_parking_near_destination(s, lat, lng, radius_km=2.0)
        assert [p["name"] for p in found] == ["甲"]
        assert found[0]["available_car"] == 12
        assert await parking_data_fresh(s) is True


# ---------- speed cameras (#15) ----------


async def test_speed_camera_snapping_respects_direction_distance_and_name(db, tmp_path):
    from src.db import speed_camera as sc
    from src.db.speed_camera import ParsedCamera, edges_for_camera

    def cam(lat, lng, direction, road="測試路1段"):
        return ParsedCamera(lat, lng, direction, 50, "x", road)

    async with db() as s:
        # Southbound camera next to a two-way road: only the southbound edge,
        # even though the cross street (橫街) is closer.
        assert await edges_for_camera(s, cam(25.00105, 121.60008, "北向南")) == [2]
        # Two-way camera: one edge per direction.
        assert await edges_for_camera(s, cam(25.0005, 121.60005, "南北雙向")) == [2, 1]
        # Direction unknown: the named road wins over the closer cross street.
        assert set(await edges_for_camera(s, cam(25.00105, 121.60008, "下山方向"))) <= {1, 2}
        # Two-way, axis unknown: nearest edge plus its reverse twin.
        assert set(await edges_for_camera(s, cam(25.0005, 121.59995, "上下山雙向"))) == {1, 2}
        # Dual carriageway: the northbound camera sits nearer the southbound
        # carriageway but belongs to the northbound one.
        assert await edges_for_camera(s, cam(25.0010, 121.61003, "南向北", "快速道路")) == [6]
        # 1 km from any road: not attached.
        assert await edges_for_camera(s, cam(25.0010, 121.6200, "北向南")) == []

        csv_path = tmp_path / "cams.csv"
        csv_path.write_text(
            "緯度,經度,速限-速度限制,拍攝方向,設置地點,設置路段\n"
            "25.00105,121.60008,50,北向南,路口A,測試路1段\n"
            "25.0005,121.60005,40,南北雙向,路口B,測試路1段\n"
            "25.0010,121.6200,50,北向南,遠方,測試路1段\n",
            encoding="utf-8-sig",
        )
        await sc.seed_speed_cameras(s, csv_path)
        rows = (await s.execute(text(
            "SELECT address, nearest_edge_id FROM speed_camera ORDER BY address, nearest_edge_id"
        ))).all()
        assert [(r.address, r.nearest_edge_id) for r in rows] == [
            ("路口A", 2), ("路口B", 1), ("路口B", 2),
        ]
        assert sc.speed_camera_status()["cameras"] == 2
        assert sc.speed_camera_status()["rows"] == 3


# ---------- VD (#16) ----------


async def test_vd_same_key_lanes_are_merged_and_counted(db):
    from src.agents.vd_traffic import VDLaneReading, insert_vd_readings

    ts = datetime.now(timezone.utc).replace(microsecond=0)
    readings = [
        VDLaneReading(ts, "VD-X", 0, 55.0, 10, 5.0),   # LinkFlow A
        VDLaneReading(ts, "VD-X", 0, 5.0, 10, 40.0),   # LinkFlow B, same LaneID
        VDLaneReading(ts, "VD-X", 1, 30.0, 4, 9.0),
    ]
    async with db() as s:
        assert await insert_vd_readings(s, readings) == 2
        assert await insert_vd_readings(s, readings) == 0
        row = (await s.execute(text(
            "SELECT avg_speed, volume FROM vd_reading WHERE vdid = 'VD-X' AND lane_no = 0"
        ))).one()
        assert row.avg_speed == pytest.approx(30.0)
        assert row.volume == 20
