"""Pure unit tests for `src/db/speed_camera.py`.

No real DB. SQLAlchemy `AsyncSession` is mocked: `session.execute(...)` returns
a `MagicMock` with chained `.scalar_one()` / `.first()` / `.all()` methods,
and `session.execute` itself is an `AsyncMock`.
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.db import speed_camera as sc_mod
from src.db.speed_camera import (
    DEFAULT_SPEED_LIMIT_KMH,
    ParsedCamera,
    SnapResult,
    camera_headings,
    edges_for_camera,
    parse_speed_cameras,
    road_match_keys,
    seed_speed_cameras,
    snap_camera_to_edge,
    speed_camera_status,
)


# ---------- parse_speed_cameras ----------


_HEADER = "緯度,經度,速限,拍攝方向,設置地點"


def _write_csv(tmp_path: Path, body: str) -> Path:
    """Write a UTF-8-with-BOM CSV (the parser opens with utf-8-sig)."""
    p = tmp_path / "cams.csv"
    p.write_text(body, encoding="utf-8-sig")
    return p


class TestParseSpeedCameras:
    def test_parses_lat_lng_and_speed_limit(self, tmp_path):
        body = (
            f"{_HEADER}\n"
            "25.04781,121.51699,40,北向,中山北路一段100號\n"
            "25.03285,121.56542,60,東向,信義路五段7號\n"
        )
        path = _write_csv(tmp_path, body)
        cams = parse_speed_cameras(path)
        assert len(cams) == 2
        assert cams[0].latitude == pytest.approx(25.04781)
        assert cams[0].longitude == pytest.approx(121.51699)
        assert cams[0].speed_limit == 40
        assert cams[0].direction == "北向"
        assert cams[0].address == "中山北路一段100號"
        assert cams[1].speed_limit == 60

    def test_blank_speed_limit_uses_default(self, tmp_path):
        body = (
            f"{_HEADER}\n"
            "25.04781,121.51699,,北向,中山北路一段100號\n"
        )
        path = _write_csv(tmp_path, body)
        cams = parse_speed_cameras(path)
        assert len(cams) == 1
        assert cams[0].speed_limit == DEFAULT_SPEED_LIMIT_KMH

    def test_zero_or_negative_speed_limit_uses_default(self, tmp_path):
        body = (
            f"{_HEADER}\n"
            "25.04781,121.51699,0,北向,Loc A\n"
        )
        path = _write_csv(tmp_path, body)
        cams = parse_speed_cameras(path)
        assert cams[0].speed_limit == DEFAULT_SPEED_LIMIT_KMH

    def test_missing_file_returns_empty(self, tmp_path):
        missing = tmp_path / "does_not_exist.csv"
        assert parse_speed_cameras(missing) == []

    def test_unparseable_lat_lng_rows_skipped(self, tmp_path):
        body = (
            f"{_HEADER}\n"
            "abc,xyz,40,北向,bad row\n"
            "25.04,,40,北向,bad row 2\n"  # missing lng
            "25.04781,121.51699,40,北向,good row\n"
        )
        path = _write_csv(tmp_path, body)
        cams = parse_speed_cameras(path)
        assert len(cams) == 1
        assert cams[0].address == "good row"

    def test_no_kaohsiung_filter_taipei_address_retained(self, tmp_path):
        """The new parser has no city filter — Taipei-mentioning addresses pass through."""
        body = (
            f"{_HEADER}\n"
            "25.04781,121.51699,50,北向,台北市中山區中山北路一段100號\n"
        )
        path = _write_csv(tmp_path, body)
        cams = parse_speed_cameras(path)
        assert len(cams) == 1
        assert "台北" in cams[0].address


    def test_speed_limit_takes_first_number_of_multi_value_cell(self, tmp_path):
        body = (
            "緯度,經度,速限-速度限制,拍攝方向,設置地點,設置路段\n"
            '25.06,121.50,"50(往北)\n60(往南)",南北雙向,昌吉街口,環河北路2段\n'
            "25.06,121.51,\\,北向南,某路口,某路\n"
        )
        cams = parse_speed_cameras(_write_csv(tmp_path, body))
        assert [c.speed_limit for c in cams] == [50, DEFAULT_SPEED_LIMIT_KMH]
        assert cams[0].road == "環河北路2段"


def test_default_csv_ships_with_the_service():
    """The CSV lives in the service (not the git-ignored data/ dir), so a
    clean checkout and the Docker image both have it."""
    path = sc_mod.DEFAULT_CSV_PATH
    assert path.parts[-2:] == ("seed", "taipei_speed_cameras.csv")
    cams = parse_speed_cameras(path)
    assert len(cams) >= sc_mod.MIN_EXPECTED_CAMERAS


# ---------- direction + name parsing ----------


@pytest.mark.parametrize(
    "direction, expected",
    [
        ("北向南", ([180.0], False)),
        ("西向東", ([90.0], False)),
        ("南往北", ([0.0], False)),
        ("東西雙向", ([90.0, 270.0], False)),
        ("南北雙向", ([180.0, 0.0], False)),
        ("上下山雙向", ([None], True)),
        ("下山方向", ([None], False)),
        ("往臺北市區", ([None], False)),
        ("", ([None], False)),
    ],
)
def test_camera_headings(direction, expected):
    assert camera_headings(direction) == expected


def test_road_match_keys_normalise_sections_and_tai():
    assert road_match_keys("承德路3段") == ("承德路三段", "承德路%")
    assert road_match_keys("臺北橋機車道下橋") == ("台北橋機車道下橋", "台北橋機車道下橋%")
    assert road_match_keys("") == (None, None)


# ---------- snapping ----------


def _snap_result(row):
    r = MagicMock()
    r.first.return_value = row
    return r


@pytest.mark.asyncio
async def test_snap_camera_to_edge_binds_heading_distance_and_road():
    cam = ParsedCamera(latitude=25.0, longitude=121.5, direction="北向南",
                       speed_limit=50, address="x", road="承德路3段")
    session = MagicMock()
    session.execute = AsyncMock(
        return_value=_snap_result(MagicMock(id=42, source_node_id=1, target_node_id=2))
    )

    out = await snap_camera_to_edge(session, cam, heading=180.0)

    assert out == SnapResult(42, 1, 2)
    params = session.execute.await_args.args[1]
    assert params["heading"] == 180.0
    assert params["max_m"] == sc_mod.MAX_SNAP_DISTANCE_M
    assert (params["road_exact"], params["road_prefix"]) == ("承德路三段", "承德路%")


@pytest.mark.asyncio
async def test_snap_camera_to_edge_returns_none_when_no_row():
    cam = ParsedCamera(latitude=25.0, longitude=121.5,
                       direction="北向", speed_limit=50, address="x")
    session = MagicMock()
    session.execute = AsyncMock(return_value=_snap_result(None))
    assert await snap_camera_to_edge(session, cam) is None


@pytest.mark.asyncio
async def test_two_way_camera_gets_one_edge_per_direction():
    cam = ParsedCamera(latitude=25.0, longitude=121.5, direction="南北雙向",
                       speed_limit=50, address="x")
    snaps = {180.0: SnapResult(10, 1, 2), 0.0: SnapResult(11, 2, 1)}

    async def fake_snap(_session, _cam, heading=None):
        return snaps[heading]

    with patch.object(sc_mod, "snap_camera_to_edge", side_effect=fake_snap):
        assert await edges_for_camera(MagicMock(), cam) == [10, 11]


@pytest.mark.asyncio
async def test_one_way_camera_gets_only_its_direction():
    cam = ParsedCamera(latitude=25.0, longitude=121.5, direction="西向東",
                       speed_limit=50, address="x")
    snap = AsyncMock(return_value=SnapResult(10, 1, 2))
    with patch.object(sc_mod, "snap_camera_to_edge", snap), \
         patch.object(sc_mod, "reverse_edge_id", AsyncMock(return_value=99)) as rev:
        assert await edges_for_camera(MagicMock(), cam) == [10]
    assert snap.await_args.args[2] == 90.0
    rev.assert_not_awaited()


@pytest.mark.asyncio
async def test_two_way_camera_with_unknown_axis_adds_reverse_twin():
    cam = ParsedCamera(latitude=25.0, longitude=121.5, direction="上下山雙向",
                       speed_limit=50, address="x")
    with patch.object(sc_mod, "snap_camera_to_edge", AsyncMock(return_value=SnapResult(10, 1, 2))), \
         patch.object(sc_mod, "reverse_edge_id", AsyncMock(return_value=20)):
        assert await edges_for_camera(MagicMock(), cam) == [10, 20]


@pytest.mark.asyncio
async def test_camera_without_matching_edge_gets_no_rows():
    cam = ParsedCamera(latitude=25.0, longitude=121.5, direction="北向南",
                       speed_limit=50, address="x")
    with patch.object(sc_mod, "snap_camera_to_edge", AsyncMock(return_value=None)):
        assert await edges_for_camera(MagicMock(), cam) == []


# ---------- seed_speed_cameras ----------


def _scalar(value):
    r = MagicMock()
    r.scalar_one.return_value = value
    return r


def _session(*results):
    session = MagicMock()
    session.execute = AsyncMock(side_effect=list(results))
    session.add_all = MagicMock()
    session.commit = AsyncMock()
    return session


@pytest.mark.asyncio
async def test_seed_skips_when_table_already_populated(tmp_path):
    session = _session(_scalar(150), _scalar(143))
    with patch.object(sc_mod, "parse_speed_cameras") as mock_parse:
        await seed_speed_cameras(session, tmp_path / "cams.csv")
    mock_parse.assert_not_called()
    session.add_all.assert_not_called()
    assert speed_camera_status()["cameras"] == 143
    assert speed_camera_status()["ok"] is True


@pytest.mark.asyncio
async def test_seed_reports_missing_data(tmp_path):
    session = _session(_scalar(0))
    with patch.object(sc_mod, "parse_speed_cameras", return_value=[]):
        await seed_speed_cameras(session, tmp_path / "cams.csv")
    session.add_all.assert_not_called()
    session.commit.assert_not_called()
    assert speed_camera_status()["ok"] is False


@pytest.mark.asyncio
async def test_seed_skips_when_traffic_edge_empty(tmp_path):
    session = _session(_scalar(0), _scalar(0))
    fake_cams = [ParsedCamera(latitude=25.04, longitude=121.51, direction="北向南",
                              speed_limit=50, address="A")]
    with patch.object(sc_mod, "parse_speed_cameras", return_value=fake_cams):
        await seed_speed_cameras(session, tmp_path / "cams.csv")
    session.add_all.assert_not_called()
    session.commit.assert_not_called()


@pytest.mark.asyncio
async def test_seed_stores_one_row_per_direction_and_skips_unsnapped(tmp_path, monkeypatch):
    monkeypatch.setattr(sc_mod, "MIN_EXPECTED_CAMERAS", 1)
    session = _session(_scalar(0), _scalar(10))
    fake_cams = [
        ParsedCamera(latitude=25.04, longitude=121.51, direction="東西雙向",
                     speed_limit=50, address="A"),
        ParsedCamera(latitude=25.05, longitude=121.52, direction="北向南",
                     speed_limit=60, address="B"),
        ParsedCamera(latitude=25.06, longitude=121.53, direction="北向南",
                     speed_limit=40, address="far away"),
    ]
    edges = {"A": [111, 112], "B": [222], "far away": []}

    async def fake_edges(_session, cam):
        return edges[cam.address]

    with patch.object(sc_mod, "parse_speed_cameras", return_value=fake_cams), \
         patch.object(sc_mod, "edges_for_camera", side_effect=fake_edges):
        await seed_speed_cameras(session, tmp_path / "cams.csv")

    objs = session.add_all.call_args.args[0]
    assert sorted(int(o.nearest_edge_id) for o in objs) == [111, 112, 222]
    assert sorted({float(o.latitude) for o in objs}) == [25.04, 25.05]
    session.commit.assert_awaited_once()
    assert speed_camera_status()["cameras"] == 2
    assert speed_camera_status()["rows"] == 3
