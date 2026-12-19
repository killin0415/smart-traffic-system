import csv
from unittest.mock import patch

import httpx
import pytest

from scripts.list_tdx_cctv import ccd_id, main


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://hls.bote.gov.taipei/live/index.html?a=b&id=001", "001"),
        ("https://example.org/v?noid=123", ""),
        ("invalid", ""),
        (None, ""),
        ("https://[bad", ""),
        ("?id=", ""),
    ],
)
def test_extract_ccd_id(url, expected):
    assert ccd_id(url) == expected


@pytest.mark.parametrize("missing", ["TDX_CLIENT_ID", "TDX_CLIENT_SECRET"])
def test_credentials_checked_before_any_io(tmp_path, monkeypatch, capsys, missing):
    monkeypatch.setenv("TDX_CLIENT_ID", "test")
    monkeypatch.setenv("TDX_CLIENT_SECRET", "test")
    monkeypatch.delenv(missing)
    with patch("httpx.Client.send", side_effect=AssertionError("network")):
        assert main(["--out", str(tmp_path / "out.csv")]) != 0
    assert missing in capsys.readouterr().err
    assert not list(tmp_path.iterdir())


def test_token_then_authorized_csv(tmp_path, monkeypatch):
    monkeypatch.setenv("TDX_CLIENT_ID", "test")
    monkeypatch.setenv("TDX_CLIENT_SECRET", "secret")

    def tdx(request):
        if request.method == "POST":
            assert b"grant_type=client_credentials" in request.content
            return httpx.Response(200, json={"access_token": "token"})
        assert request.url.path.endswith("/CCTV/City/Taipei")
        assert request.headers["Authorization"] == "Bearer token"
        return httpx.Response(
            200,
            json={
                "CCTVs": [
                    {
                        "CCTVID": "T001",
                        "RoadName": "仁愛路",
                        "RoadDirection": "E",
                        "PositionLat": 25,
                        "PositionLon": 121,
                        "VideoStreamURL": "https://test/?id=001",
                    }
                ]
            },
        )

    output = tmp_path / "cameras.csv"
    assert main(["--out", str(output)], transport=httpx.MockTransport(tdx)) == 0
    with output.open(encoding="utf-8-sig") as f:
        (row,) = csv.DictReader(f)
    assert (row["CCTVID"], row["RoadName"], row["ccd_id"]) == ("T001", "仁愛路", "001")
