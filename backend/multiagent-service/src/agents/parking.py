"""
Taipei parking-lot integration (臺北市停車場資訊 V2, "TCMSV" feeds).

Dataset page: https://data.taipei/dataset/detail?id=d5c0656b-5250-4179-a491-c94daa56ef2c

Static metadata (`parking_lot`) comes from TCMSV_alldesc.xml, seeded by
`seed_parking_lots`. The feed's lot IDs are strings ("TPE0001",
"TPE1234U01"), kept in `parking_lot.source_id`; `parking_lot.id` stays our
integer surrogate, so the wire format (`ParkingSuggestion.id: int`) is
unchanged. Coordinates arrive as TWD97 TM2 zone 121 (EPSG:3826) and PostGIS
converts them to WGS84 on insert.

Dynamic availability (`parking_availability`) comes from
TCMSV_allavailable.xml, polled by `run_periodic_parking_refresh`. Each
reading carries the feed's own UPDATETIME, not our fetch time. A feed that
stops updating therefore ages out of `query_parking_near_destination`
instead of being served as live. Negative counts (the feed uses -9) mean
"no data" and are stored as NULL.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Iterable

import httpx
from sqlalchemy import text
from sqlalchemy.dialects.postgresql import insert as pg_insert

from src.db.models import ParkingAvailability

logger = logging.getLogger(__name__)

TCMSV_DESC_URL = os.getenv(
    "PARKING_DESC_URL",
    "https://tcgbusfs.blob.core.windows.net/blobtcmsv/TCMSV_alldesc.xml",
)
TCMSV_AVAILABLE_URL = os.getenv(
    "PARKING_AVAILABLE_URL",
    "https://tcgbusfs.blob.core.windows.net/blobtcmsv/TCMSV_allavailable.xml",
)
DEFAULT_REFRESH_INTERVAL_SECONDS = int(os.getenv("PARKING_REFRESH_SECONDS", "300"))
# Readings older than this are not offered as suggestions. The feed updates
# every few minutes; 20 min tolerates a few missed polls.
MAX_AVAILABILITY_AGE_MINUTES = int(os.getenv("PARKING_MAX_AGE_MINUTES", "20"))
HTTP_TIMEOUT_SECONDS = 30

_TAIPEI_TZ = timezone(timedelta(hours=8))
_MAX_SOURCE_ID_LEN = 32
_MONTHS = {
    m: i
    for i, m in enumerate(
        ("Jan", "Feb", "Mar", "Apr", "May", "Jun",
         "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"),
        start=1,
    )
}
# "Sat Dec 19 22:50:00 CST 2026". CST is Taiwan time (UTC+8) here.
_UPDATETIME_RE = re.compile(
    r"^[A-Za-z]{3}\s+([A-Za-z]{3})\s+(\d{1,2})\s+(\d{2}):(\d{2}):(\d{2})\s+(?:[A-Z]{2,4}\s+)?(\d{4})$"
)


class ParkingFeedError(ValueError):
    """The feed could not be parsed into usable records."""


@dataclass
class ParkingLotRecord:
    source_id: str
    name: str | None
    address: str | None
    total_car: int | None
    total_motor: int | None
    tw97x: float
    tw97y: float


@dataclass
class ParkingReading:
    ts: datetime
    source_id: str
    available_car: int | None
    available_motor: int | None


# ---------- parsing ----------


def _count(value: str | None) -> int | None:
    """Non-negative integer count, or None (blank, garbage or the -9 sentinel)."""
    if value is None:
        return None
    try:
        n = int(float(value.strip()))
    except (TypeError, ValueError):
        return None
    return n if n >= 0 else None


def _text(park: ET.Element, tag: str) -> str | None:
    value = park.findtext(tag)
    if value is None:
        return None
    value = value.strip()
    return value or None


def parse_update_time(value: str | None) -> datetime | None:
    """Parse the feed's UPDATETIME into an aware datetime, or None."""
    if not value:
        return None
    value = value.strip()
    m = _UPDATETIME_RE.match(value)
    if m:
        mon, day, hh, mm, ss, year = m.groups()
        month = _MONTHS.get(mon.title())
        if month is None:
            return None
        try:
            return datetime(int(year), month, int(day), int(hh), int(mm), int(ss), tzinfo=_TAIPEI_TZ)
        except ValueError:
            return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=_TAIPEI_TZ)


def _root(content: bytes | str) -> ET.Element:
    try:
        return ET.fromstring(content)
    except ET.ParseError as exc:
        raise ParkingFeedError(f"feed is not well-formed XML: {exc}") from exc


def _source_id(park: ET.Element) -> str | None:
    sid = _text(park, "ID")
    if not sid or len(sid) > _MAX_SOURCE_ID_LEN:
        return None
    return sid


def parse_parking_desc_xml(content: bytes | str) -> list[ParkingLotRecord]:
    """Parse TCMSV_alldesc.xml. Lots without an ID or TW97 position are skipped."""
    out: list[ParkingLotRecord] = []
    for park in _root(content).iter("PARK"):
        sid = _source_id(park)
        if sid is None:
            continue
        try:
            x = float(_text(park, "TW97X") or "")
            y = float(_text(park, "TW97Y") or "")
        except ValueError:
            continue
        if x <= 0 or y <= 0:
            continue
        out.append(
            ParkingLotRecord(
                source_id=sid,
                name=_text(park, "NAME"),
                address=_text(park, "ADDRESS"),
                total_car=_count(_text(park, "TOTALCAR")),
                total_motor=_count(_text(park, "TOTALMOTOR")),
                tw97x=x,
                tw97y=y,
            )
        )
    return out


def parse_parking_availability_xml(
    content: bytes | str,
    fallback_ts: datetime | None = None,
) -> list[ParkingReading]:
    """Parse TCMSV_allavailable.xml.

    Every reading is stamped with the feed's UPDATETIME. A feed without a
    readable UPDATETIME is rejected unless the caller passes `fallback_ts`:
    stamping it with "now" would make stale counts look live.
    """
    root = _root(content)
    ts = parse_update_time(root.findtext("UPDATETIME")) or fallback_ts
    if ts is None:
        raise ParkingFeedError("availability feed has no readable UPDATETIME")
    out: list[ParkingReading] = []
    for park in root.iter("PARK"):
        sid = _source_id(park)
        if sid is None:
            continue
        out.append(
            ParkingReading(
                ts=ts,
                source_id=sid,
                available_car=_count(_text(park, "AVAILABLECAR")),
                available_motor=_count(_text(park, "AVAILABLEMOTOR")),
            )
        )
    return out


# ---------- fetching ----------


async def _get(url: str, client: httpx.AsyncClient | None) -> bytes:
    owns_client = client is None
    if owns_client:
        client = httpx.AsyncClient(timeout=HTTP_TIMEOUT_SECONDS)
    try:
        response = await client.get(url)
        response.raise_for_status()
        return response.content
    finally:
        if owns_client:
            await client.aclose()


async def fetch_parking_lots_static(
    client: httpx.AsyncClient | None = None,
    url: str = TCMSV_DESC_URL,
) -> list[ParkingLotRecord]:
    return parse_parking_desc_xml(await _get(url, client))


async def fetch_parking_availability(
    client: httpx.AsyncClient | None = None,
    url: str = TCMSV_AVAILABLE_URL,
) -> list[ParkingReading]:
    return parse_parking_availability_xml(await _get(url, client))


# ---------- storage ----------

# Idempotent upgrade for volumes created before `source_id` existed
# (infra/init-db/04-parking-tables.sql only runs on an empty volume).
_SCHEMA_STATEMENTS = (
    "ALTER TABLE parking_lot ADD COLUMN IF NOT EXISTS source_id VARCHAR(32)",
    "CREATE UNIQUE INDEX IF NOT EXISTS ux_parking_lot_source_id ON parking_lot (source_id)",
    "CREATE SEQUENCE IF NOT EXISTS parking_lot_id_seq OWNED BY parking_lot.id",
    "ALTER TABLE parking_lot ALTER COLUMN id SET DEFAULT nextval('parking_lot_id_seq')",
    "SELECT setval('parking_lot_id_seq', COALESCE((SELECT max(id) FROM parking_lot), 0) + 1, false)",
)

_UPSERT_LOT_SQL = text(
    """
    INSERT INTO parking_lot
        (source_id, name, address, total_car, total_motor, latitude, longitude, geom)
    SELECT :source_id, :name, :address, :total_car, :total_motor, ST_Y(p), ST_X(p), p
    FROM (
        SELECT ST_Transform(ST_SetSRID(ST_MakePoint(:x, :y), 3826), 4326) AS p
    ) t
    WHERE ST_Y(p) BETWEEN 21.5 AND 26.5 AND ST_X(p) BETWEEN 119.0 AND 122.5
    ON CONFLICT (source_id) DO UPDATE SET
        name        = EXCLUDED.name,
        address     = EXCLUDED.address,
        total_car   = EXCLUDED.total_car,
        total_motor = EXCLUDED.total_motor,
        latitude    = EXCLUDED.latitude,
        longitude   = EXCLUDED.longitude,
        geom        = EXCLUDED.geom
    """
)


async def ensure_parking_schema(session) -> None:
    for stmt in _SCHEMA_STATEMENTS:
        await session.execute(text(stmt))
    await session.commit()


async def count_source_lots(session) -> int:
    return int(
        (await session.execute(
            text("SELECT count(*) FROM parking_lot WHERE source_id IS NOT NULL")
        )).scalar_one()
    )


async def upsert_parking_lots(session, records: Iterable[ParkingLotRecord]) -> int:
    """Insert or update lots by `source_id`. Returns the number of records sent."""
    rows = [
        {
            "source_id": r.source_id,
            "name": r.name[:255] if r.name else None,
            "address": r.address[:512] if r.address else None,
            "total_car": r.total_car,
            "total_motor": r.total_motor,
            "x": r.tw97x,
            "y": r.tw97y,
        }
        for r in records
    ]
    if not rows:
        return 0
    await session.execute(_UPSERT_LOT_SQL, rows)
    await session.commit()
    return len(rows)


async def seed_parking_lots(session, client: httpx.AsyncClient | None = None) -> int:
    """Load static lot metadata unless the table already holds source lots.

    Network and feed errors are logged and swallowed so the service still
    boots; the refresh loop retries the seed while the table is empty.
    Returns the number of lots stored by this call.
    """
    await ensure_parking_schema(session)
    existing = await count_source_lots(session)
    if existing > 0:
        logger.info("parking_lot already has %d source lots, skipping seed", existing)
        return 0
    try:
        records = await fetch_parking_lots_static(client)
    except (httpx.HTTPError, ParkingFeedError) as exc:
        logger.warning("parking_lot seed failed (%s); service continues", type(exc).__name__)
        _status["last_error"] = f"static: {type(exc).__name__}"
        return 0
    if not records:
        logger.warning("parking_lot seed: no lots parsed from the static feed")
        return 0
    stored = await upsert_parking_lots(session, records)
    after = await count_source_lots(session)
    logger.info("parking_lot seed: %d lots parsed, %d stored", stored, after)
    return after


async def insert_parking_readings(session, readings: Iterable[ParkingReading]) -> int:
    """Store readings and return how many rows were actually inserted.

    Readings for lots missing from `parking_lot` and repeats of an
    already-stored feed timestamp are not counted.
    """
    readings = list(readings)
    if not readings:
        return 0
    lot_ids = dict(
        (await session.execute(
            text("SELECT source_id, id FROM parking_lot WHERE source_id IS NOT NULL")
        )).all()
    )
    rows = [
        {
            "ts": r.ts,
            "lot_id": lot_ids[r.source_id],
            "available_car": r.available_car,
            "available_motor": r.available_motor,
        }
        for r in readings
        if r.source_id in lot_ids
    ]
    unknown = len(readings) - len(rows)
    if unknown:
        logger.info("parking refresh: %d readings for lots not in parking_lot", unknown)
    if not rows:
        return 0
    stmt = (
        pg_insert(ParkingAvailability)
        .values(rows)
        .on_conflict_do_nothing(index_elements=["ts", "lot_id"])
        .returning(ParkingAvailability.lot_id)
    )
    inserted = len((await session.execute(stmt)).all())
    await session.commit()
    return inserted


# ---------- source health ----------

_status: dict = {
    "last_attempt_at": None,
    "last_success_at": None,
    "feed_time": None,
    "readings": 0,
    "inserted": 0,
    "last_error": None,
}


def parking_source_status(now: datetime | None = None) -> dict:
    """Snapshot of the availability feed's health, for /health."""
    now = now or datetime.now(timezone.utc)
    feed_time = _status["feed_time"]
    fresh = bool(
        feed_time and now - feed_time <= timedelta(minutes=MAX_AVAILABILITY_AGE_MINUTES)
    )

    def iso(v):
        return v.isoformat() if isinstance(v, datetime) else v

    return {
        "fresh": fresh,
        "feed_time": iso(feed_time),
        "last_success_at": iso(_status["last_success_at"]),
        "last_attempt_at": iso(_status["last_attempt_at"]),
        "readings": _status["readings"],
        "inserted": _status["inserted"],
        "last_error": _status["last_error"],
    }


async def refresh_parking_once(session_factory) -> int:
    """One poll: fetch availability, seed static lots if missing, store."""
    _status["last_attempt_at"] = datetime.now(timezone.utc)
    readings = await fetch_parking_availability()
    async with session_factory() as session:
        if readings and await count_source_lots(session) == 0:
            await seed_parking_lots(session)
        inserted = await insert_parking_readings(session, readings)
    _status.update(
        last_success_at=datetime.now(timezone.utc),
        feed_time=readings[0].ts if readings else _status["feed_time"],
        readings=len(readings),
        inserted=inserted,
        last_error=None,
    )
    logger.info(
        "parking refresh: feed_time=%s readings=%d inserted=%d",
        _status["feed_time"], len(readings), inserted,
    )
    return inserted


async def run_periodic_parking_refresh(
    session_factory,
    interval_seconds: int = DEFAULT_REFRESH_INTERVAL_SECONDS,
) -> None:
    """Background loop: parking availability refresh every `interval_seconds`."""
    logger.info("Parking refresher starting — interval=%ds", interval_seconds)
    while True:
        try:
            await refresh_parking_once(session_factory)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            _status["last_error"] = type(exc).__name__
            logger.warning("parking refresh failed: %s: %s", type(exc).__name__, exc)
        await asyncio.sleep(interval_seconds)
