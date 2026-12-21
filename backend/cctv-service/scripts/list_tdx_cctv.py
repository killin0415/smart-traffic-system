"""Export Taipei CCTV metadata. This command never opens a video stream."""

import argparse
import csv
import os
import sys
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx

TOKEN = (
    "https://tdx.transportdata.tw/auth/realms/TDXConnect/protocol/openid-connect/token"
)
CAMERAS = "https://tdx.transportdata.tw/api/basic/v2/Road/Traffic/CCTV/City/Taipei"
COLUMNS = (
    "CCTVID",
    "RoadName",
    "RoadDirection",
    "PositionLat",
    "PositionLon",
    "VideoStreamURL",
    "ccd_id",
)


def ccd_id(url: str | None) -> str:
    try:
        return parse_qs(urlsplit(url or "").query).get("id", [""])[0]
    except ValueError:
        return ""


def main(argv=None, *, transport=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args(argv)
    required = ("TDX_CLIENT_ID", "TDX_CLIENT_SECRET")
    missing = [key for key in required if not os.getenv(key, "").strip()]
    if missing:
        print("Missing " + ", ".join(missing), file=sys.stderr)
        return 1
    try:
        with httpx.Client(timeout=20, transport=transport) as client:
            token = (
                client.post(
                    TOKEN,
                    data={
                        "grant_type": "client_credentials",
                        "client_id": os.environ["TDX_CLIENT_ID"],
                        "client_secret": os.environ["TDX_CLIENT_SECRET"],
                    },
                )
                .raise_for_status()
                .json()["access_token"]
            )
            response = client.get(
                CAMERAS,
                params={"$format": "JSON"},
                headers={"Authorization": f"Bearer {token}"},
            )
            rows = response.raise_for_status().json()["CCTVs"]
        args.out.parent.mkdir(parents=True, exist_ok=True)
        with args.out.open("w", encoding="utf-8-sig", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=COLUMNS, extrasaction="ignore")
            writer.writeheader()
            for row in rows:
                writer.writerow({**row, "ccd_id": ccd_id(row.get("VideoStreamURL"))})
    except (httpx.HTTPError, KeyError, TypeError, ValueError, OSError) as exc:
        print(f"TDX CCTV: {exc}", file=sys.stderr)
        return 1
    print(f"{len(rows)} cameras → {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
