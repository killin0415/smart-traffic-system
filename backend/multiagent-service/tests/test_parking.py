"""Pure unit tests for src.agents.parking + query_parking_near_destination.

No real DB, no real network. Feed fixtures are synthetic: made-up IDs,
names and coordinates in the TCMSV XML shape.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

from src.agents import parking
from src.agents.parking import (
    ParkingFeedError,
    ParkingReading,
    fetch_parking_availability,
    insert_parking_readings,
    parking_source_status,
    parse_parking_availability_xml,
    parse_parking_desc_xml,
    parse_update_time,
    run_periodic_parking_refresh,
)
from src.agents.routing import _parking_for_destination, query_parking_near_destination

TW = timezone(timedelta(hours=8))

DESC_XML = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<DATA>
    <UPDATETIME>Sat Dec 19 22:50:00 CST 2026</UPDATETIME>
    <PARK>
        <ID>TPE9001</ID>
        <NAME>測試停車場甲</NAME>
        <ADDRESS>測試路1號</ADDRESS>
        <TEL>0000-0000</TEL>
        <TW97X>302000.5</TW97X>
        <TW97Y>2771000.25</TW97Y>
        <TOTALCAR>120</TOTALCAR>
        <TOTALMOTOR>0</TOTALMOTOR>
    </PARK>
    <PARK>
        <ID>TPE9002U01</ID>
        <NAME>測試停車場乙</NAME>
        <TW97X>303000</TW97X>
        <TW97Y>2772000</TW97Y>
        <TOTALCAR>-9</TOTALCAR>
    </PARK>
    <PARK><ID>TPE9003</ID><NAME>沒有座標</NAME><TW97X></TW97X><TW97Y>2772000</TW97Y></PARK>
    <PARK><ID>TPE9004</ID><TW97X>0</TW97X><TW97Y>0</TW97Y></PARK>
    <PARK><ID></ID><TW97X>303000</TW97X><TW97Y>2772000</TW97Y></PARK>
</DATA>
"""

AVAIL_XML = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<DATA>
    <UPDATETIME>Sat Dec 19 22:50:00 CST 2026</UPDATETIME>
    <PARK><ID>TPE9001</ID><AVAILABLECAR>42</AVAILABLECAR><AVAILABLEMOTOR>-9</AVAILABLEMOTOR></PARK>
    <PARK><ID>TPE9002U01</ID><AVAILABLECAR>-9</AVAILABLECAR><AVAILABLEMOTOR>3</AVAILABLEMOTOR></PARK>
    <PARK><ID>TPE9005</ID><AVAILABLECAR>abc</AVAILABLECAR></PARK>
</DATA>
"""


# ---------- parsing ----------


def test_parse_update_time_reads_taiwan_cst():
    ts = parse_update_time("Sat Dec 19 22:50:00 CST 2026")
    assert ts == datetime(2026, 12, 19, 22, 50, tzinfo=TW)
    assert ts.utcoffset() == timedelta(hours=8)


@pytest.mark.parametrize("value", [None, "", "yesterday", "Sat Foo 19 22:50:00 CST 2026"])
def test_parse_update_time_rejects_garbage(value):
    assert parse_update_time(value) is None


def test_parse_desc_keeps_string_ids_and_tw97_coordinates():
    lots = parse_parking_desc_xml(DESC_XML.encode("utf-8"))
    assert [lot.source_id for lot in lots] == ["TPE9001", "TPE9002U01"]
    first = lots[0]
    assert first.name == "測試停車場甲"
    assert first.address == "測試路1號"
    assert (first.tw97x, first.tw97y) == (302000.5, 2771000.25)
    assert (first.total_car, first.total_motor) == (120, 0)
    assert lots[1].total_car is None  # -9 sentinel means "no data"


def test_parse_availability_stamps_feed_time_not_fetch_time():
    readings = parse_parking_availability_xml(AVAIL_XML)
    assert [r.source_id for r in readings] == ["TPE9001", "TPE9002U01", "TPE9005"]
    assert {r.ts for r in readings} == {datetime(2026, 12, 19, 22, 50, tzinfo=TW)}
    assert (readings[0].available_car, readings[0].available_motor) == (42, None)
    assert (readings[1].available_car, readings[1].available_motor) == (None, 3)
    assert readings[2].available_car is None


def test_parse_availability_without_updatetime_is_rejected():
    body = "<DATA><PARK><ID>TPE9001</ID><AVAILABLECAR>5</AVAILABLECAR></PARK></DATA>"
    with pytest.raises(ParkingFeedError):
        parse_parking_availability_xml(body)
    fallback = datetime(2026, 1, 1, tzinfo=timezone.utc)
    assert parse_parking_availability_xml(body, fallback_ts=fallback)[0].ts == fallback


@pytest.mark.parametrize("body", ["", "not xml", "[]", "<DATA><PARK>"])
def test_parse_rejects_malformed_feeds(body):
    with pytest.raises(ParkingFeedError):
        parse_parking_desc_xml(body)


# ---------- fetching ----------


@pytest.mark.asyncio
async def test_fetch_parking_availability_parses_response_body():
    response = MagicMock()
    response.content = AVAIL_XML.encode("utf-8")
    response.raise_for_status = MagicMock()
    client = MagicMock()
    client.get = AsyncMock(return_value=response)

    out = await fetch_parking_availability(client=client, url="http://example/test")

    client.get.assert_awaited_once_with("http://example/test")
    assert len(out) == 3 and all(isinstance(r, ParkingReading) for r in out)


@pytest.mark.asyncio
async def test_fetch_parking_availability_propagates_http_errors():
    request = httpx.Request("GET", "http://x")
    response = MagicMock()
    response.raise_for_status = MagicMock(
        side_effect=httpx.HTTPStatusError(
            "500", request=request, response=httpx.Response(500, request=request)
        )
    )
    client = MagicMock()
    client.get = AsyncMock(return_value=response)

    with pytest.raises(httpx.HTTPStatusError):
        await fetch_parking_availability(client=client, url="http://x")


# ---------- insert_parking_readings ----------


def _result(rows):
    r = MagicMock()
    r.all = MagicMock(return_value=rows)
    return r


@pytest.mark.asyncio
async def test_insert_parking_readings_empty_returns_zero_no_execute():
    session = MagicMock()
    session.execute = AsyncMock()
    session.commit = AsyncMock()

    assert await insert_parking_readings(session, []) == 0
    session.execute.assert_not_awaited()
    session.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_insert_parking_readings_maps_source_ids_and_counts_real_inserts():
    ts = datetime(2026, 12, 19, 22, 50, tzinfo=TW)
    readings = [
        ParkingReading(ts=ts, source_id="TPE9001", available_car=10, available_motor=2),
        ParkingReading(ts=ts, source_id="TPE9002U01", available_car=None, available_motor=None),
        ParkingReading(ts=ts, source_id="TPE-UNKNOWN", available_car=7, available_motor=0),
    ]
    session = MagicMock()
    # 1st call: source_id -> id map. 2nd: INSERT ... RETURNING (one row was a duplicate).
    session.execute = AsyncMock(
        side_effect=[_result([("TPE9001", 11), ("TPE9002U01", 12)]), _result([(11,)])]
    )
    session.commit = AsyncMock()

    inserted = await insert_parking_readings(session, readings)

    assert inserted == 1
    stmt = session.execute.await_args_list[1].args[0]
    params = stmt.compile().params
    lot_ids = {v for k, v in params.items() if k.startswith("lot_id")}
    assert lot_ids == {11, 12}  # unknown lot skipped, ids mapped to the surrogate
    session.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_insert_parking_readings_unknown_lots_only_skips_insert():
    ts = datetime(2026, 12, 19, tzinfo=TW)
    session = MagicMock()
    session.execute = AsyncMock(return_value=_result([]))
    session.commit = AsyncMock()

    n = await insert_parking_readings(
        session, [ParkingReading(ts=ts, source_id="TPE0001", available_car=1, available_motor=0)]
    )

    assert n == 0
    session.execute.assert_awaited_once()  # only the id lookup
    session.commit.assert_not_awaited()


# ---------- refresh loop + source health ----------


class _Ctx:
    def __init__(self, session):
        self.session = session

    async def __aenter__(self):
        return self.session

    async def __aexit__(self, exc_type, exc, tb):
        return False


@pytest.fixture
def reset_status(monkeypatch):
    monkeypatch.setattr(parking, "_status", {
        "last_attempt_at": None, "last_success_at": None, "feed_time": None,
        "readings": 0, "inserted": 0, "last_error": None,
    })


@pytest.mark.asyncio
async def test_run_periodic_parking_refresh_loops_and_survives_errors(reset_status):
    """Iteration 1 fails (HTTPError, recorded), iteration 2 stores data,
    the third sleep cancels the loop."""
    ts = datetime.now(TW)
    session = MagicMock()
    iteration = {"i": 0}

    async def _fake_fetch():
        iteration["i"] += 1
        if iteration["i"] == 1:
            raise httpx.HTTPError("boom")
        return [ParkingReading(ts=ts, source_id="TPE9001", available_car=5, available_motor=0)]

    sleeps = {"n": 0}

    async def _fast_sleep(_secs):
        sleeps["n"] += 1
        if sleeps["n"] == 1:
            assert parking._status["last_error"] == "HTTPError"
        if sleeps["n"] >= 3:
            raise asyncio.CancelledError

    with patch.object(parking, "fetch_parking_availability", new=AsyncMock(side_effect=_fake_fetch)), \
         patch.object(parking, "count_source_lots", new=AsyncMock(return_value=1)), \
         patch.object(parking, "insert_parking_readings", new=AsyncMock(return_value=1)) as ins, \
         patch.object(parking, "seed_parking_lots", new=AsyncMock()) as seed, \
         patch("src.agents.parking.asyncio.sleep", new=_fast_sleep):
        with pytest.raises(asyncio.CancelledError):
            await run_periodic_parking_refresh(lambda: _Ctx(session), interval_seconds=300)

    assert iteration["i"] == 3
    assert ins.await_count == 2
    seed.assert_not_awaited()
    status = parking_source_status()
    assert status["fresh"] is True
    assert status["last_error"] is None
    assert (status["readings"], status["inserted"]) == (1, 1)


@pytest.mark.asyncio
async def test_refresh_retries_static_seed_while_lot_table_is_empty(reset_status):
    ts = datetime.now(TW)
    session = MagicMock()
    with patch.object(parking, "fetch_parking_availability", new=AsyncMock(return_value=[
            ParkingReading(ts=ts, source_id="TPE9001", available_car=5, available_motor=0)])), \
         patch.object(parking, "count_source_lots", new=AsyncMock(return_value=0)), \
         patch.object(parking, "insert_parking_readings", new=AsyncMock(return_value=0)), \
         patch.object(parking, "seed_parking_lots", new=AsyncMock(return_value=0)) as seed:
        await parking.refresh_parking_once(lambda: _Ctx(session))
    seed.assert_awaited_once_with(session)


def test_source_status_goes_stale_when_feed_time_stops_moving(reset_status):
    now = datetime(2026, 12, 19, 23, 0, tzinfo=TW)
    parking._status["feed_time"] = now - timedelta(minutes=5)
    assert parking_source_status(now)["fresh"] is True
    parking._status["feed_time"] = now - timedelta(days=7)
    assert parking_source_status(now)["fresh"] is False


@pytest.mark.asyncio
async def test_run_periodic_parking_refresh_propagates_cancellation():
    """asyncio.CancelledError escapes the except block (re-raised)."""

    async def _cancelled():
        raise asyncio.CancelledError

    with patch.object(parking, "fetch_parking_availability", new=AsyncMock(side_effect=_cancelled)):
        with pytest.raises(asyncio.CancelledError):
            await run_periodic_parking_refresh(MagicMock(), interval_seconds=1)


# ---------- seeding ----------


@pytest.mark.asyncio
async def test_seed_skips_when_source_lots_exist():
    session = MagicMock()
    with patch.object(parking, "ensure_parking_schema", new=AsyncMock()), \
         patch.object(parking, "count_source_lots", new=AsyncMock(return_value=1790)), \
         patch.object(parking, "fetch_parking_lots_static", new=AsyncMock()) as fetch:
        assert await parking.seed_parking_lots(session) == 0
    fetch.assert_not_awaited()


@pytest.mark.asyncio
async def test_seed_survives_feed_errors(reset_status):
    session = MagicMock()
    with patch.object(parking, "ensure_parking_schema", new=AsyncMock()), \
         patch.object(parking, "count_source_lots", new=AsyncMock(return_value=0)), \
         patch.object(parking, "fetch_parking_lots_static",
                      new=AsyncMock(side_effect=ParkingFeedError("bad"))), \
         patch.object(parking, "upsert_parking_lots", new=AsyncMock()) as upsert:
        assert await parking.seed_parking_lots(session) == 0
    upsert.assert_not_awaited()


@pytest.mark.asyncio
async def test_upsert_sends_tw97_coordinates_for_postgis_conversion():
    session = MagicMock()
    session.execute = AsyncMock()
    session.commit = AsyncMock()
    lots = parse_parking_desc_xml(DESC_XML)

    assert await parking.upsert_parking_lots(session, lots) == 2

    sql, rows = session.execute.await_args.args
    assert "3826" in str(sql) and "4326" in str(sql)
    assert "ON CONFLICT (source_id)" in str(sql)
    assert rows[0]["source_id"] == "TPE9001"
    assert (rows[0]["x"], rows[0]["y"]) == (302000.5, 2771000.25)


# ---------- parking status on routes ----------


@pytest.mark.asyncio
async def test_parking_status_tells_no_data_from_no_space():
    session = MagicMock()
    with patch("src.agents.routing.query_parking_near_destination",
               new=AsyncMock(return_value=[{"id": 1}])):
        assert await _parking_for_destination(session, 25.0, 121.5) == ([{"id": 1}], "ok")
    with patch("src.agents.routing.query_parking_near_destination", new=AsyncMock(return_value=[])), \
         patch("src.agents.routing.parking_data_fresh", new=AsyncMock(return_value=True)):
        assert await _parking_for_destination(session, 25.0, 121.5) == ([], "none_nearby")
    with patch("src.agents.routing.query_parking_near_destination", new=AsyncMock(return_value=[])), \
         patch("src.agents.routing.parking_data_fresh", new=AsyncMock(return_value=False)):
        assert await _parking_for_destination(session, 25.0, 121.5) == ([], "unavailable")
    with patch("src.agents.routing.query_parking_near_destination",
               new=AsyncMock(side_effect=RuntimeError("db down"))):
        assert await _parking_for_destination(session, 25.0, 121.5) == ([], "unavailable")


@pytest.mark.asyncio
async def test_query_parking_passes_max_age_to_sql():
    result = MagicMock()
    result.all = MagicMock(return_value=[])
    session = MagicMock()
    session.execute = AsyncMock(return_value=result)

    await query_parking_near_destination(session, lat=25.05, lng=121.55, max_age_minutes=15)

    sql, params = session.execute.await_args.args
    assert params["max_age_min"] == 15
    assert "make_interval(mins => :max_age_min)" in str(sql)


# ---------- query_parking_near_destination ----------


def _parking_row(**kwargs):
    m = MagicMock()
    for k, v in kwargs.items():
        setattr(m, k, v)
    return m


@pytest.mark.asyncio
async def test_query_parking_near_destination_serialises_rows():
    rows = [
        _parking_row(
            id=1,
            name="Lot A",
            address="addr A",
            latitude=25.05,
            longitude=121.55,
            available_car=20,
            distance_m=123.456789,
        ),
        _parking_row(
            id=2,
            name="Lot B",
            address="addr B",
            latitude=25.06,
            longitude=121.56,
            available_car=5,
            distance_m=999.99,
        ),
    ]
    result = MagicMock()
    result.all = MagicMock(return_value=rows)

    session = MagicMock()
    session.execute = AsyncMock(return_value=result)

    out = await query_parking_near_destination(session, lat=25.05, lng=121.55)

    assert isinstance(out, list)
    assert len(out) == 2
    assert out[0] == {
        "id": 1,
        "name": "Lot A",
        "address": "addr A",
        "latitude": 25.05,
        "longitude": 121.55,
        "available_car": 20,
        "distance_m": 123.5,  # rounded to 1 decimal
    }
    assert out[1]["distance_m"] == 1000.0  # round(999.99, 1)
    # Ensure id is int
    assert isinstance(out[0]["id"], int)
    assert isinstance(out[0]["available_car"], int)


@pytest.mark.asyncio
async def test_query_parking_near_destination_empty_returns_empty_list():
    result = MagicMock()
    result.all = MagicMock(return_value=[])

    session = MagicMock()
    session.execute = AsyncMock(return_value=result)

    out = await query_parking_near_destination(session, lat=25.05, lng=121.55)
    assert out == []


@pytest.mark.asyncio
async def test_query_parking_near_destination_default_min_avail_is_10():
    """The :min_avail bound parameter defaults to 10 and is delegated to SQL
    (no Python-side filter on rows)."""
    # Row with available_car well below default 10 — must still be returned
    # (SQL would filter, but the function does not).
    rows = [
        _parking_row(
            id=1,
            name="Tiny",
            address="x",
            latitude=25.0,
            longitude=121.5,
            available_car=2,  # < 10
            distance_m=10.0,
        ),
    ]
    result = MagicMock()
    result.all = MagicMock(return_value=rows)
    session = MagicMock()
    session.execute = AsyncMock(return_value=result)

    out = await query_parking_near_destination(session, lat=25.05, lng=121.55)

    # No Python-side filter: row is returned despite available_car < 10.
    assert len(out) == 1

    # Inspect the bound parameters of the SQL execute call.
    session.execute.assert_awaited_once()
    args, kwargs = session.execute.await_args
    # Second positional arg is the bound-parameter dict.
    params = args[1] if len(args) > 1 else kwargs.get("parameters") or kwargs.get("params") or {}
    assert params.get("min_avail") == 10
    assert params.get("lat") == 25.05
    assert params.get("lng") == 121.55
    # radius_km=1.0 default → radius_m=1000
    assert params.get("radius_m") == pytest.approx(1000.0)
    # top default 5
    assert params.get("top_n") == 5


@pytest.mark.asyncio
async def test_query_parking_near_destination_passes_through_overrides():
    result = MagicMock()
    result.all = MagicMock(return_value=[])
    session = MagicMock()
    session.execute = AsyncMock(return_value=result)

    await query_parking_near_destination(
        session, lat=25.0, lng=121.5, radius_km=2.5, top=7, min_available=3
    )

    args, _ = session.execute.await_args
    params = args[1]
    assert params["min_avail"] == 3
    assert params["radius_m"] == pytest.approx(2500.0)
    assert params["top_n"] == 7
