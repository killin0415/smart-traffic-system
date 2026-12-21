# data-init snapshot

`taipei-graph.dump` + `taipei-graph.meta` are produced by
`bash infra/data-init/export-snapshot.sh` from a stack where `data-init`
already finished. The dump includes the directed graph, restriction inventory,
compiled policy and VD stations. Metadata binds the edition to its PBF SHA-256,
recipe (including bbox and rules), table counts and dump SHA-256. A legacy
snapshot cannot be used for car routing.

Road data: [© OpenStreetMap contributors](https://www.openstreetmap.org/copyright)
under the ODbL, via [Geofabrik](https://download.geofabrik.de/asia/taiwan.html).
See the [acceptance and migration guide](../../../references/car-routing-acceptance.md).

Force a full rebuild anyway with `FORCE_REBUILD=1`.
