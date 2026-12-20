#!/usr/bin/env bash
# Run from the repo root. Refuse stale rules, or a build from a different recipe.
set -euo pipefail
export MSYS_NO_PATHCONV=1
container="${DB_CONTAINER:-traffic_db}"
db="${POSTGRES_DB:-traffic_data}"
user="${POSTGRES_USER:-admin}"
recipe=$(bash scripts/car_recipe.sh "${BBOX:-121.45,24.96,121.67,25.21}")
query() { docker exec "$container" psql -U "$user" -d "$db" -X -qAt -v ON_ERROR_STOP=1 -c "$1"; }
manifest() {
    query "SELECT source_hash, jsonb_array_length(rules->'inventory'), (SELECT count(*) FROM traffic_node),
                  (SELECT count(*) FROM traffic_edge), (SELECT count(*) FROM vd_static)
           FROM verified_car_policy WHERE recipe='$recipe'"
}
before=$(manifest)
IFS='|' read -r source inventory nodes edges vd <<< "$before"
if [[ ! "$source" =~ ^[0-9a-f]{64}$ || "$inventory" -lt 1 || "$nodes" -lt 1000 ||
      "$edges" -lt 1 || "$vd" -lt 1 ]]; then
    echo "Missing, incomplete, or out-of-date car graph. Run data-init before export." >&2
    exit 1
fi
out=infra/data-init/seed/taipei-graph
tmp=$(mktemp "$out.XXXXXX")
trap 'rm -f -- "$tmp" "$tmp.meta"' EXIT
docker exec "$container" pg_dump -U "$user" -d "$db" -Fc -Z9 --data-only \
    --no-owner --no-privileges -t traffic_node -t traffic_edge -t traffic_car_policy -t vd_static > "$tmp"
[[ -s "$tmp" && "$before" == "$(manifest)" ]] || { echo "Graph changed during export" >&2; exit 1; }
{
    echo "recipe=$recipe"
    echo "source=$source"
    echo "inventory=$inventory"
    echo "nodes=$nodes"
    echo "edges=$edges"
    echo "vd_static=$vd"
    echo "dump=$(sha256sum "$tmp" | cut -d' ' -f1)"
} > "$tmp.meta"
mv "$tmp" "$out.dump"
mv "$tmp.meta" "$out.meta"
echo "Wrote $out.dump ($nodes nodes, $edges edges, $inventory restrictions, $vd stations)."
