# Smart Traffic System Architecture

This document summarizes the current system architecture from the codebase.
The diagram uses a C4 Container style: user-facing clients, application
containers, infrastructure services, persistent stores, and external systems.

## Container Diagram

```mermaid
flowchart LR
    user["User<br/>Browser"]
    operator["Local operator<br/>127.0.0.1:8010"]

    subgraph client["Client"]
        spa["frontend<br/>React 19 + TypeScript<br/>Leaflet map + chat UI"]
        nginx["nginx runtime<br/>serves SPA<br/>reverse proxy /api/*"]
    end

    subgraph backend["Application Services"]
        main["main-service<br/>Spring Boot 4 + Kotlin<br/>REST API + Kafka bridge"]
        pending["PendingRequestStore<br/>correlation ID wait/complete<br/>30s timeout"]
        multi["multiagent-service<br/>FastAPI + Python/uv<br/>Kafka consumer + agents"]
        routing["A* routing engine<br/>in-memory RoadGraph<br/>live edge weights"]
        chat["ChatAgent<br/>DeepSeek tool-calling<br/>plan_route tool"]
        geocode["Geocoding agent<br/>Nominatim client"]
        refresh["Background refreshers<br/>TDX VD + parking availability"]
        cctv["cctv-service<br/>YOLO + Deep SORT<br/>phase counter + decision tree"]
        overlay["QueueAwareWeightProvider<br/>base weights + approach delays<br/>30 s expiry check"]
    end

    subgraph messaging["Messaging"]
        kafka["Kafka<br/>request/response + queue.event"]
        zk["ZooKeeper"]
        kafka_ui["Kafka UI<br/>optional inspector"]
    end

    subgraph data["Data Stores"]
        db["TimescaleDB / PostgreSQL + PostGIS<br/>traffic_node, traffic_edge<br/>vd_reading, speed_camera<br/>parking_lot, parking_availability"]
        redis["Redis<br/>cache infrastructure"]
        clips["Local camera clips<br/>read-only MP4 + sidecars"]
    end

    subgraph bootstrap["Bootstrap / One-shot Jobs"]
        data_init["data-init container<br/>restore snapshot or build from OSM<br/>graph + turn rules + VD in one transaction"]
        scripts["scripts/<br/>load_car_graph.sh<br/>build_car_graph.py, car_*.sql<br/>post_build_snap_vd.sql"]
        osm_cache["osm_data volume<br/>taiwan-latest.osm.pbf cache"]
    end

    subgraph external["External Systems"]
        deepseek["DeepSeek API<br/>OpenAI-compatible chat"]
        nominatim["OpenStreetMap Nominatim<br/>address geocoding"]
        tdx["TDX Traffic Live VD<br/>Taipei live speeds"]
        player["Taipei CCTV player<br/>bounded HLS segment"]
        taipei["data.taipei<br/>parking availability"]
        geofabrik["Geofabrik OSM extract<br/>Taiwan PBF"]
    end

    user -->|"loads app / interacts"| nginx
    nginx -->|"static assets"| spa
    spa -->|"fetch /api/v1/route<br/>/api/v1/chat/message<br/>/api/v1/geocode"| nginx
    nginx -->|"proxy /api/*"| main
    spa -->|"GET /cctv/cameras/…/snapshot.jpg<br/>observedAt"| nginx
    nginx -->|"snapshot GET only, dynamic DNS"| cctv
    operator -->|"replay / live-segment / stop"| cctv
    clips -->|"replay with annotated phases"| cctv
    player -->|"one segment, at most 150 s"| cctv
    cctv -->|"queue.event keyed by camera_id"| kafka

    main -->|"register correlation ID"| pending
    main -->|"produce route.request<br/>chat.request<br/>geocode.request"| kafka
    kafka -->|"consume route.response<br/>chat.response<br/>geocode.response<br/>traffic.alerts"| main
    main -->|"complete pending request"| pending
    pending -->|"HTTP JSON response"| main

    kafka -->|"consume request topics"| multi
    kafka -->|"queue.event, no reply"| multi
    multi -->|"validated event on main loop"| overlay
    multi --> routing
    multi --> chat
    multi --> geocode
    multi --> refresh
    multi -->|"publish response topics"| kafka

    routing -->|"load graph + query cameras/parking"| db
    refresh -->|"insert live readings<br/>rebuild weights"| db
    refresh -->|"rebuild base weights"| overlay
    overlay -->|"apply weights + freeze route snapshot"| routing
    main -->|"JPA datasource"| db
    main -->|"Spring Redis config"| redis
    multi -->|"DATABASE_URL"| db
    multi -->|"REDIS_URL"| redis

    chat -->|"chat completions<br/>tool calls"| deepseek
    chat -->|"place names"| geocode
    chat -->|"plan_route tool"| routing
    geocode -->|"search requests"| nominatim
    refresh -->|"VD live polling"| tdx
    refresh -->|"parking polling"| taipei

    data_init --> scripts
    geofabrik -->|"download PBF"| data_init
    data_init -->|"seed road graph + static data"| db
    data_init --> osm_cache

    zk --> kafka
    kafka_ui --> kafka
```

## Main Runtime Flows

### Route Planning

1. The React SPA calls `POST /api/v1/route` through nginx or the Vite dev proxy.
2. `main-service` validates coordinates, creates a UUID correlation ID, stores a
   pending future, and publishes `route.request`.
3. `multiagent-service` consumes `route.request`, runs A* over the in-memory
   `RoadGraph`, enriches the best routes with speed cameras, queue evidence
   and parking suggestions, and publishes `route.response`.
4. `main-service` consumes `route.response`, completes the matching pending
   request, and returns HTTP JSON to the SPA. If no response arrives within
   30 seconds, it returns HTTP 504.

### Optional CCTV Queue Evidence

1. Each configured camera has one worker. Replay uses labelled green phases;
   live segments use the calibrated signal region. The worker tracks only the
   original queue through each green. It keeps one redacted decision still
   and a separate redacted preview in memory. Raw media is not served.
2. The worker publishes an ordered `queue.event` at the end of each complete
   cycle and one final `offline` on shutdown, replacement, or failure. These
   are not requests: the consumer validates the key, UTC time and payload,
   then applies updates on the same event loop as A* and VD weight refresh.
3. Clearance and traffic level are separate. The latest queue at green
   onset sets the cost: at least eight vehicles or two consecutive uncleared
   cycles is heavy (one period); zero or one vehicle with no residual and
   a cleared classification is light (zero); otherwise moderate (a quarter
   period). Without a measured period, use `QUEUE_DEFAULT_CYCLE_S` (120).
   For each matched inbound edge, add the largest candidate delay (scaled
   by `QUEUE_PENALTY_CYCLES`, default 1) to its VD base *once*. Equal delays use
   the smallest camera ID. Offline removes only that camera immediately;
   the 30-second sweep expires active observations older than `QUEUE_STALE_S`
   (default 300). Duplicate and older events cannot revive a retired delay.
   Events more than five seconds ahead of the consumer clock are discarded
   before recording their timestamp, so clock errors cannot block later stops.
4. Before any database await, routing freezes the evidence, computes the
   selected routes and searches again with base weights to identify an
   affected original route. Both ETAs include interior signal stops
   (20 seconds each by default, excluding origin and destination). Each
   alternative's `timeBreakdown` shows driving, signal count and wait, and
   CCTV seconds from the same search. The map uses `trafficLevel` when
   available and falls back to the clearance state on older responses.
   `queueDelayMin` is already part of the ETA; `queueBaseline` is a comparison,
   not another surcharge. Only a raw cost difference above one second sets
   `rerouted`. The same payload is available through chat; the LLM sees only
   the existing route summary, not camera data.
5. The web map reflects the last query, not a push feed. It requests the
   exact `observedAt` still; a replaced image returns 404, not a newer frame.
   Control requests stay local. An absent camera service does not prevent
   route planning or nginx startup. See the [service runbook](../backend/cctv-service/README.md).

### Chat With Optional Route Result

1. The SPA calls `POST /api/v1/chat/message`.
2. `main-service` bridges the request to `chat.request` with the same
   correlation ID pattern.
3. `multiagent-service` forwards the message to `ChatAgent`.
4. `ChatAgent` calls DeepSeek when `DEEPSEEK_API_KEY` is available. If the model
   chooses the `plan_route` tool, it names the two places; the agent geocodes
   them with Nominatim and invokes the same routing engine.
5. `chat.response` includes a natural-language `reply`, `suggested_actions`,
   and optional `route_payload`. `main-service` maps `route_payload` to
   `routeResult` for the frontend.

### Geocoding

1. The SPA calls `GET /api/v1/geocode?q=...&cityHint=...&limit=...`.
2. `main-service` publishes `geocode.request`.
3. `multiagent-service` calls OpenStreetMap Nominatim with a custom User-Agent
   and rate limiting.
4. Results are returned through `geocode.response` and then to the SPA as HTTP
   JSON.

### Live Data And Bootstrap

1. `data-init` seeds the database by downloading/caching the Geofabrik Taiwan
   OSM PBF, running `osm2pgsql`, building `traffic_node` / `traffic_edge`, and
   seeding VD static metadata.
2. On startup, `multiagent-service` loads the road graph from PostGIS into
   memory and builds initial dynamic edge weights.
3. Background refreshers periodically poll TDX VD live traffic and data.taipei
   parking availability, insert readings into TimescaleDB/PostGIS, rebuild
   weight models, and apply new edge weights to the in-memory graph.

## Codebase Mapping

| Area | Files |
| --- | --- |
| Full stack compose | `infra/docker-compose.yml` |
| Frontend app and API clients | `frontend/src/App.tsx`, `frontend/src/api/*.ts`, `frontend/nginx.conf`, `frontend/vite.config.ts` |
| REST to Kafka bridge | `backend/main-service/src/main/kotlin/com/potato/mainservice/controller/*.kt`, `backend/main-service/src/main/kotlin/com/potato/mainservice/kafka/*.kt` |
| Multiagent startup/runtime | `backend/multiagent-service/main.py`, `backend/multiagent-service/src/kafka/runtime.py` |
| Kafka topic handlers | `backend/multiagent-service/src/kafka/consumer.py`, `backend/multiagent-service/src/kafka/producer.py` |
| CCTV capture, inference and events | `backend/cctv-service/main.py`, `backend/cctv-service/src/pipeline.py`, `backend/cctv-service/src/publisher.py` |
| Queue validation and weights | `backend/multiagent-service/src/agents/queue_event.py`, `backend/multiagent-service/src/agents/queue_overlay.py` |
| Route evidence on the map | `frontend/src/lib/queueOverlay.ts`, `frontend/src/components/MapView.tsx`, `frontend/src/components/QueueDetailPanel.tsx` |
| Routing and tool interface | `backend/multiagent-service/src/agents/routing.py`, `backend/multiagent-service/src/mcp_servers/routing_tool.py` |
| Chat, geocoding, live data | `backend/multiagent-service/src/agents/chat_agent.py`, `backend/multiagent-service/src/agents/geocoding.py`, `backend/multiagent-service/src/agents/vd_traffic.py`, `backend/multiagent-service/src/agents/parking.py` |
| Database models | `backend/multiagent-service/src/db/models.py`, `infra/init-db/*.sql` |
| Data bootstrap | `infra/data-init/entrypoint.sh`, `scripts/build_graph_from_osm.sql`, `scripts/seed_vd_static.py`, `scripts/post_build_snap_vd.sql` |
