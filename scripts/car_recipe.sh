#!/usr/bin/env bash
# Run from repo root or /app inside data-init. Keep the exact same inputs
# for export, ordinary restart and fresh builds, including rule-only changes.
set -euo pipefail
export LC_ALL=C
{
    echo "bbox=$1"
    printf %s "${PBF_URL:-}" | sha256sum | cut -d' ' -f1
    for f in scripts/car_*.sql scripts/{load_car_graph,car_recipe}.sh \
             scripts/{build_car_graph,seed_vd_static}.py scripts/post_build_snap_vd.sql \
             infra/init-db/{06-default-maxspeed-fn,07-car-routing}.sql \
             backend/multiagent-service/src/road_rules/*.py; do
        echo "$f"
        tr -d '\r' < "$f"
    done
} | sha256sum | cut -d' ' -f1
