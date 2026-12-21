"""data-init only: prepare all COPY inputs before a database transaction starts."""
import asyncio
import csv
import sys
from dataclasses import astuple
from pathlib import Path

from scripts.seed_vd_static import fetch_vd_static

from src.road_rules.ingest import prepare_files


async def main(target: Path, recipe: str, source_hash: str) -> None:
    # No upserts to the live VD table while a replacement graph is still building.
    records, _ = await asyncio.gather(
        fetch_vd_static(),
        asyncio.to_thread(prepare_files, target / "roads.osm", target / "inventory.osm",
                          target, recipe, source_hash),
    )
    by_id = {record.vdid: record for record in records}
    if not by_id:
        raise ValueError("VD source returned no valid stations")
    with (target / "vd.csv").open("w", encoding="utf-8", newline="") as out:
        csv.writer(out).writerows(astuple(by_id[key]) for key in sorted(by_id))


if __name__ == "__main__":
    asyncio.run(main(Path(sys.argv[1]), sys.argv[2], sys.argv[3]))
