# Smart Traffic System

End-to-end demo stack for a Taipei-area smart traffic navigation system.

## Components

- **`backend/main-service/`** — Spring Boot 4.0 (Kotlin). Exposes the public
  REST API and bridges to multiagent via Kafka.
- **`backend/multiagent-service/`** — FastAPI + custom Kafka consumer (Python /
  `uv`). Hosts the routing agent, chat agent, geocoding agent, and the
  TDX/VD/parking ingestion loops.
- **[`backend/cctv-service/`](backend/cctv-service/README.md)** — optional queue detection.
  Local controls are at `http://127.0.0.1:8010` only. The frontend proxies **only**
  `GET /cctv/cameras/{camera_id}/snapshot.jpg?observedAt=...` (de-identified JPEG),
  never camera commands or raw clips. No trained model or clips? Routing still
  works with VD speeds; no queue delay is added.
- **`frontend/`** — Vite + React 19 + TypeScript + Tailwind v3 + Leaflet
  single-page demo app.
- **`infra/`** — `docker-compose.yml` for TimescaleDB, Kafka, ZooKeeper, plus
  Dockerfiles for the four application services and a one-shot `data-init`
  container that seeds the Taipei road graph.

## Quick start (Docker — one command)

For running on a fresh machine. Builds all four application images, brings
up the infra, seeds the Taipei road graph, and serves the SPA on
<http://localhost:5173>.

`data-init` verifies the bundled Taipei road graph, passenger-car restrictions
and VD stations together. On a source or recipe change (or `FORCE_REBUILD=1`)
it rebuilds from the Taiwan OSM extract and the VD feed. A legacy node count
is not sufficient: **back up the database and stop the old application before
upgrading**. The legacy volume did not cover the HA image's actual data
directory. **Do not run `down` or re-create the old database container before
backing it up and testing the restore.** See the [upgrade guide](references/car-routing-acceptance.md#部署升級與回滾).
The OSM-derived graph contains [© OpenStreetMap contributors](https://www.openstreetmap.org/copyright)
data, distributed under the ODbL.

Use `data-init` for all car-graph and VD refreshes, not the legacy standalone
`scripts/seed_vd_static.py` upsert. Configure `BBOX` and `PBF_URL` consistently
for data-init and the routing service when using a custom source.

`data-init` publishes the graph, turn policy and VD stations in one
transaction, so a failed run leaves the previous version in place. A re-run
exits early once the stored graph is verified for the current recipe, and
rebuilds when a recipe script, `BBOX` or the source extract changed. The export
script (`infra/data-init/export-snapshot.sh`) refuses to write a snapshot that
doesn't match the scripts in your working tree: re-export after changing them,
or every fresh start runs the full OSM build.

```powershell
# 1. Copy env template and fill in your DeepSeek key (TDX is optional).
Copy-Item .env.example .env
notepad .env

# 2. Bring everything up.
docker compose -f infra/docker-compose.yml --env-file .env up -d --build
```

Wait for `data-init` to exit successfully — track it with:

```powershell
docker logs -f stm_data_init
```

Then open <http://localhost:5173>.

All ports are published on `127.0.0.1` only. Other machines can't reach
them unless you opt in (`FRONTEND_BIND=0.0.0.0` for the SPA when demoing from
a phone). A deployment beyond your own machine needs its own access control
and credentials; the defaults (`admin` / `secret`) are for local use only.

| Port | Service | Purpose |
|---|---|---|
| 5173 | frontend (nginx) | SPA + reverse-proxies `/api/*` to main-service |
| 8010 | cctv-service | Loopback-only control API and redacted snapshots |
| 8081 | main-service | REST API (also reachable through the SPA proxy) |
| 8090 | kafka-ui | Kafka inspector, off by default: `docker compose -f infra/docker-compose.yml --profile tools up -d kafka-ui` |
| 5432 | timescaledb | DB (for local tooling) |
| 6379 | redis | Chat history |
| 9092 | kafka | External listener (local dev) |

Health: `GET /health/live` answers as soon as a process is up.
`GET /health` (and `/api/v1/health`) returns 200 only once requests can be
answered: Kafka partitions assigned, road graph loaded, multiagent ready.
Before that it returns 503, and the SPA's plan and send buttons show "啟動中".

Tear down: `docker compose -f infra/docker-compose.yml down` keeps the
database volume (`timescale_pgdata`); add `-v` to also wipe the seeded DB and
OSM cache.

### Upgrading an existing stack: the database volume moved

Earlier versions mounted the DB volume at `/var/lib/postgresql/data`, but the
TimescaleDB HA image keeps its data in `/home/postgres/pgdata/data`. The data
therefore lived only inside the container, and re-creating the container
started from an empty database. The volume is now `timescale_pgdata`, mounted
at the real data directory, so it survives `down` / `up` and re-creates.

If an old `traffic_db` container holds data you want to keep (road graph and
VD static are re-seeded by `data-init` automatically; VD/parking history is
not), back it up **before** re-creating it:

```powershell
docker exec traffic_db pg_dump -U admin -d traffic_data -Fc -f /tmp/traffic_data.dump
docker cp traffic_db:/tmp/traffic_data.dump .\traffic_data.dump
```

Check that the dump restores (for example into a throwaway container) before
removing the old container. To restore TimescaleDB hypertables, follow
TimescaleDB's pg_dump / pg_restore procedure (`timescaledb_pre_restore()` /
`timescaledb_post_restore()`). The old, empty `infra_postgres_data` volume can
be deleted afterwards.

## Local development

### 1. Infra + data

Requires Docker Desktop. This starts the DB, Redis, Kafka, creates the Kafka
topics (`kafka-init`) and seeds the road graph + VD static data (`data-init`).
An empty DB has no road network until `data-init` has finished.

```powershell
docker compose -f infra/docker-compose.yml --env-file .env up -d timescaledb redis zookeeper kafka kafka-init data-init
docker logs -f stm_data_init    # wait for "publication complete" / "verified existing car graph"
```

### 2. main-service (Kotlin)

```powershell
Set-Location backend\main-service
.\gradlew.bat bootRun
# Listens on :8081 (8080 is reserved on Windows hosts that run EDB / PEM Apache)
```

### 3. multiagent-service (Python, via uv)

```powershell
Set-Location backend\multiagent-service
uv sync --all-extras
uv run python main.py
# FastAPI on :8000; Kafka consumer threads start in the lifespan hook.
# Reads ..\..\.env (DATABASE_URL / KAFKA_BOOTSTRAP_SERVERS point at localhost).
```

On start it seeds speed cameras from `seed/taipei_speed_cameras.csv` and
parking lots from the Taipei TCMSV feed if those tables are empty. `/health`
reports both data sources under `data` (informational, not part of readiness).

### 4. frontend (Vite dev server)

```powershell
Set-Location frontend
npm install            # first time only
npm run dev
# Vite dev server on :5173
# /api/* is proxied to http://localhost:8081 — no CORS config needed.
```

Open <http://localhost:5173>.

### 5. Optional CCTV detection

See [camera setup, recording and training](backend/cctv-service/README.md).
Run `uv run python main.py` in `backend/cctv-service`. To enable the overlay
outside Compose, add `queue.event` to the multiagent service's
`KAFKA_SUBSCRIBE_TOPICS` alongside the three request topics. Re-run a route
query to see the latest cycle; the map does not poll or add the delay twice.

### Tests

| Service | Command |
|---|---|
| multiagent (unit) | `Set-Location backend\multiagent-service; uv run --all-extras pytest -m "not integration"` |
| multiagent (integration, needs Docker) | `Set-Location backend\multiagent-service; uv run --all-extras pytest -m integration` |
| main-service | `Set-Location backend\main-service; .\gradlew.bat test` |
| cctv-service | `Set-Location backend\cctv-service; uv run pytest` |
| frontend | `Set-Location frontend; npm test` (Vitest, run-once) |

### Type / build checks (frontend)

```powershell
Set-Location frontend
npx tsc --noEmit       # type check only
npm run build          # full production build → dist/
```

## Known limitations

- **main-service runs as a single instance.** Replies come back over Kafka
  and are matched to the waiting HTTP request in that JVM's memory. With two
  replicas in the same consumer group, a reply can land on the instance that
  isn't waiting and the request times out (504). Scaling out needs reply
  routing per instance first.
- **ETAs are approximate.** They combine live VD speeds with a fixed 20 s wait
  per signal. On nine routes compared with Google Maps on 2026-12-22, all were
  within ±50% (mean absolute gap 18%), but congested trips can be
  underestimated. See `references/taipei-opendata-rebuild-implementation.md`.
- **Chat takes the first geocoding match.** It looks up the places you name on
  Nominatim, inside the `BBOX` area, and does not ask which one you meant when a
  name is ambiguous. The form's address search lists the candidates instead.
- **Places cars cannot reach are moved.** When an endpoint is behind a gate or a
  closure (松山機場's airside roads, 西門町 during pedestrian hours), the route
  uses the nearest road connected to the main network, up to 2 km away. The app
  shows how far it moved. It does not look for a car park entrance or a drop-off
  point.
- **Address search is explicit** (Enter / 搜尋 button), not autocomplete: the
  public Nominatim service forbids autocomplete use.
- **Parking availability is only offered while fresh.** Readings older than
  `PARKING_MAX_AGE_MINUTES` (default 20) are ignored; routes then report
  `parkingStatus: "unavailable"` instead of zero free spaces.

## OpenSpec workflow

Active changes live under `openspec/changes/<change-name>/`. Use the
`/opsx:*` skills to propose, continue, apply, and archive changes — see
`CLAUDE.md` for the review required after propose and apply.
