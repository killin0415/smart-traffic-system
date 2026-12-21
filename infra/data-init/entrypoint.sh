#!/usr/bin/env bash
# Load a verified car graph from the bundled snapshot or a regional OSM extract.
set -euo pipefail

DB_HOST="${DB_HOST:-timescaledb}"
DB_PORT="${DB_PORT:-5432}"
DB_NAME="${POSTGRES_DB:-traffic_data}"
DB_USER="${POSTGRES_USER:-admin}"
DB_PASSWORD="${POSTGRES_PASSWORD:-secret}"

export PGPASSWORD="$DB_PASSWORD" PGHOST="$DB_HOST" PGPORT="$DB_PORT" \
       PGUSER="$DB_USER" PGDATABASE="$DB_NAME"

log() { echo "[data-init] $(date +%H:%M:%S) $*" >&2; }

log "waiting for $DB_HOST:$DB_PORT to accept connections..."
for _ in $(seq 1 60); do
    pg_isready -q && break
    sleep 2
done
if ! pg_isready -q; then
    log "ERROR: postgres did not become ready"
    exit 1
fi

exec bash /app/scripts/load_car_graph.sh
