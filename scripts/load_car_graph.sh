#!/usr/bin/env bash
# Runs in data-init after PG* has been set by entrypoint.sh.
set -euo pipefail
cd /app
scripts=/app/scripts
default_bbox=121.45,24.96,121.67,25.21
bbox="${BBOX:-$default_bbox}"
snapshot="${SNAPSHOT_PATH:-/app/seed/taipei-graph.dump}"
meta="${snapshot%.dump}.meta"
pbf=/data/osm/taiwan-latest.osm.pbf
url="${PBF_URL:-https://download.geofabrik.de/asia/taiwan-latest.osm.pbf}"
if [[ -n "${PBF_URL:-}" ]]; then
    # A caller selecting another source must not silently receive the
    # standard cached Taiwan extract (or a snapshot of that other source).
    key=$(printf %s "$url" | sha256sum | cut -d' ' -f1)
    pbf="/data/osm/$key.osm.pbf"
fi
minimum="${SKIP_MIN_NODES:-1000}"
[[ "$minimum" =~ ^[1-9][0-9]*$ ]] || { echo "Invalid SKIP_MIN_NODES" >&2; exit 1; }
recipe=$(bash "$scripts/car_recipe.sh" "$bbox")
q() { psql -X -qAt -v ON_ERROR_STOP=1 -c "$1"; }
field() { sed -n "s/^$1=//p" "$meta" | tr -d '\r'; }
hash() { sha256sum "$1" | cut -d' ' -f1; }

work=$(mktemp -d)
trap 'rm -f -- "$work"/*; rmdir "$work"' EXIT
fast=0
nodes=0 edges=0 vd=0 inventory=0
source_hash=""
if [[ -s "$pbf" ]]; then source_hash=$(hash "$pbf"); fi
if [[ "${FORCE_REBUILD:-0}" != 1 ]]; then
    if [[ -z "${PBF_URL:-}" || -n "$source_hash" ]] &&
       [[ -s "$snapshot" && -s "$meta" && "$(field recipe)" == "$recipe" ]] &&
       [[ -z "$source_hash" || "$source_hash" == "$(field source)" ]]; then
        source_hash=$(field source)
        [[ "$source_hash" =~ ^[0-9a-f]{64}$ && "$(hash "$snapshot")" == "$(field dump)" ]] ||
            { echo "Damaged car snapshot" >&2; exit 1; }
        inventory=$(field inventory)
        nodes=$(field nodes)
        edges=$(field edges)
        vd=$(field vd_static)
        [[ "$nodes" =~ ^[1-9][0-9]*$ && "$edges" =~ ^[1-9][0-9]*$ &&
           "$vd" =~ ^[1-9][0-9]*$ && "$inventory" =~ ^[1-9][0-9]*$ ]] ||
            { echo "Damaged car snapshot metadata" >&2; exit 1; }
        fast=1
    fi
    # Never trust the row count alone. A verified FULL import may use a
    # fresher VD feed than the bundled snapshot; its own graph hash binds
    # those stations. Check snapshot VD count only on an actual restore.
    if [[ -n "$source_hash" ]] &&
       [[ "$(q "SELECT to_regclass('public.verified_car_policy') IS NOT NULL")" == t ]] &&
       [[ "$(q "SELECT count(*) FROM verified_car_policy
           WHERE recipe='$recipe' AND source_hash='$source_hash'
           AND jsonb_array_length(rules->'inventory') > 0
           AND ($fast = 0 OR jsonb_array_length(rules->'inventory') = $inventory)
           AND (SELECT count(*) FROM traffic_node) >= $minimum
           AND EXISTS(SELECT 1 FROM vd_static)
           AND ($fast = 0 OR ((SELECT count(*) FROM traffic_node) = $nodes
            AND (SELECT count(*) FROM traffic_edge) = $edges))")" == 1 ]]; then
        echo "[data-init] verified existing car graph ($source_hash)"
        exit 0
    fi
fi
if [[ "$fast" == 1 ]]; then
    echo "[data-init] validating and restoring car graph snapshot"
    # Decode before opening the publication transaction. Restore in FK order
    # without disabling triggers, and never import non-transactional setval.
    for table in traffic_node traffic_edge traffic_car_policy vd_static; do
        pg_restore --data-only --no-owner --no-privileges -t "$table" -f "$work/$table.sql" "$snapshot"
    done
    inputs=(-f traffic_node.sql -f traffic_edge.sql -f traffic_car_policy.sql -f vd_static.sql)
else
    mkdir -p /data/osm
    if [[ ! -s "$pbf" ]]; then
        curl -fsSL --retry 3 "$url" -o "$pbf.part"
        mv "$pbf.part" "$pbf"
        source_hash=$(hash "$pbf")
    fi
    echo "[data-init] building car graph from $source_hash"
    osmium extract --bbox "$bbox" --strategy complete_ways -o "$work/region.osm.pbf" "$pbf"
    # Independent denominator before filtering. tags-filter retains referenced
    # nodes and the role, order and identity of relation members.
    osmium cat "$work/region.osm.pbf" -t relation -o "$work/inventory.osm" -f osm,add_metadata=false
    osmium tags-filter "$work/region.osm.pbf" w/highway n/highway=traffic_signals \
        'r/type=restriction*' 'r/restriction*' -o "$work/roads.osm" -f osm,add_metadata=false
    PYTHONPATH=/app/backend/multiagent-service uv run --no-project --offline \
        python -m scripts.build_car_graph "$work" "$recipe" "$source_hash"
    inventory=$(cat "$work/count")
    inputs=(-f "$scripts/car_import.sql" -f "$scripts/post_build_snap_vd.sql" -f "$scripts/car_publish.sql")
fi
[[ "$inventory" =~ ^[1-9][0-9]*$ ]] ||
    { echo "Invalid restriction inventory" >&2; exit 1; }
# Include migrations in the publication transaction so even an older usable
# policy remains readable if decoding, re-binding or verification fails.
cd "$work"
psql -X -q --single-transaction -v ON_ERROR_STOP=1 -v recipe="$recipe" \
    -v source_hash="$source_hash" -v inventory="$inventory" -v min_nodes="$minimum" \
    -v fast="$fast" -v nodes="$nodes" -v edges="$edges" -v vd="$vd" \
    -f /app/infra/init-db/06-default-maxspeed-fn.sql -f /app/infra/init-db/07-car-routing.sql \
    -f "$scripts/car_prepare.sql" "${inputs[@]}" \
    -f "$scripts/car_rebind.sql" -f "$scripts/car_verify.sql"
echo "[data-init] car graph publication complete"
