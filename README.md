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

| Port | Service | Purpose |
|---|---|---|
| 5173 | frontend (nginx) | SPA + reverse-proxies `/api/*` to main-service |
| 8010 | cctv-service | Loopback-only control API and redacted snapshots |
| 8081 | main-service | REST API (also reachable through the SPA proxy) |
| 8090 | kafka-ui | Optional Kafka inspector |
| 5432 | timescaledb | DB (exposed for local tooling) |
| 6379 | redis | Cache |
| 9092 | kafka | External listener |

Tear down: `docker compose -f infra/docker-compose.yml down` (add `-v` to
also wipe the seeded DB and OSM cache).

## Local development

### 1. Infra

```powershell
docker compose -f infra/docker-compose.yml up -d --build timescaledb redis kafka zookeeper kafka-init data-init
docker compose -f infra/docker-compose.yml wait data-init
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
uv sync
uv run python main.py
# FastAPI on :8000; Kafka consumer threads start in the lifespan hook.
```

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
| multiagent | `Set-Location backend\multiagent-service; uv run pytest` |
| main-service | `Set-Location backend\main-service; .\gradlew.bat test` |
| cctv-service | `Set-Location backend\cctv-service; uv run pytest` |
| frontend | `Set-Location frontend; npm test` (Vitest, run-once) |

### Type / build checks (frontend)

```powershell
Set-Location frontend
npx tsc --noEmit       # type check only
npm run build          # full production build → dist/
```

## OpenSpec workflow

Active changes live under `openspec/changes/<change-name>/`. Use the
`/opsx:*` skills to propose, continue, apply, and archive changes — see
`CLAUDE.md` for the review required after propose and apply.
