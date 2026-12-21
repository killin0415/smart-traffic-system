-- Applied to new volumes by Postgres, and to retained volumes by data-init.
-- OSM identifiers are not truncated to the int32 IDs used on the wire.
ALTER TABLE traffic_node ADD COLUMN IF NOT EXISTS osm_node_id bigint;
ALTER TABLE traffic_edge ADD COLUMN IF NOT EXISTS osm_way_id bigint;
ALTER TABLE traffic_edge ADD COLUMN IF NOT EXISTS osm_forward boolean;

CREATE TABLE IF NOT EXISTS traffic_car_policy (
    singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
    recipe text NOT NULL,
    source_hash text NOT NULL,
    graph_hash text NOT NULL,
    policy_hash text NOT NULL,
    rules jsonb NOT NULL
);

-- Bind rules to the actual directed graph and its VD snaps, not just counts.
-- These checks run at publication / startup, never for a route request.
CREATE OR REPLACE FUNCTION car_graph_hash() RETURNS text LANGUAGE sql STABLE AS $$
    SELECT encode(sha256(convert_to(
        coalesce((SELECT string_agg(n::text, E'\n' ORDER BY id) FROM traffic_node n), '')
        || E'\n--\n' ||
        coalesce((SELECT string_agg(e::text, E'\n' ORDER BY id) FROM traffic_edge e), '')
        || E'\n--\n' ||
        coalesce((SELECT string_agg(v::text, E'\n' ORDER BY vdid COLLATE "C") FROM vd_static v), ''),
        'UTF8')), 'hex')
$$;

CREATE OR REPLACE FUNCTION car_policy_hash(recipe text, source_hash text, graph_hash text, rules jsonb)
RETURNS text LANGUAGE sql IMMUTABLE AS $$
    SELECT encode(sha256(convert_to(jsonb_build_array($1, $2, $3, $4)::text, 'UTF8')), 'hex')
$$;

CREATE OR REPLACE FUNCTION publish_car_policy(recipe text, source_hash text, rules jsonb)
RETURNS void LANGUAGE sql AS $$
    WITH graph AS MATERIALIZED (SELECT car_graph_hash() AS hash)
    INSERT INTO traffic_car_policy(recipe, source_hash, graph_hash, policy_hash, rules)
    SELECT $1, $2, hash, car_policy_hash($1,$2,hash,$3), $3 FROM graph
$$;

-- Verify the dump *inside* the transaction, before a service ever reads it.
-- Validate every consecutive pair, including interior segments of via ways.
CREATE OR REPLACE FUNCTION car_document_valid(doc jsonb) RETURNS boolean LANGUAGE sql STABLE AS $$
    WITH records AS (
        SELECT item, pos FROM jsonb_array_elements(doc->'relations') WITH ORDINALITY AS r(item, pos)
    ), paths AS MATERIALIZED (
        SELECT value AS path FROM jsonb_array_elements(doc->'barriers')
        UNION ALL
        SELECT p.value FROM jsonb_array_elements(doc->'timed_barriers') AS gate,
            LATERAL jsonb_array_elements(gate->1) AS p
        UNION ALL
        SELECT p.value FROM records, LATERAL jsonb_each(item->'bans') AS ban,
            LATERAL jsonb_array_elements(ban.value) AS p
    )
    SELECT doc->>'version' = '1'
       AND doc ?& ARRAY['inventory','relations','barriers','timed','timed_barriers','publication']
       AND doc->'publication'->>'compiler' ~ '^[0-9a-f]{64}$'
       AND doc->'publication'->>'source_key' ~ '^[0-9a-f]{64}$'
       AND doc->'publication'->>'bbox' <> ''
       AND jsonb_array_length(doc->'inventory') > 0
       AND jsonb_array_length(doc->'inventory') = (SELECT count(*) FROM records)
       AND jsonb_array_length(doc->'inventory') = (SELECT count(DISTINCT item->'id') FROM records)
       AND NOT EXISTS (
           SELECT FROM records WHERE item->'id' IS DISTINCT FROM doc->'inventory'->(pos::int - 1)
              OR NOT item ?& ARRAY['tags','members','reason','status','bans']
              OR item->>'status' NOT IN ('exact','guarded','exempt','unreachable')
              OR (item->>'status' IN ('exact','guarded')) <> (item->'bans' <> '{}'::jsonb)
       )
       AND NOT EXISTS (
           SELECT FROM jsonb_array_elements(doc->'timed') AS t
           LEFT JOIN traffic_edge e ON e.id = (t->>0)::int WHERE e.id IS NULL
       )
       AND NOT EXISTS (SELECT FROM paths WHERE jsonb_array_length(path) < 2)
       AND NOT EXISTS (
           SELECT FROM paths CROSS JOIN LATERAL generate_series(1, jsonb_array_length(path)-1) AS i
           LEFT JOIN traffic_edge a ON a.id = (path->>(i-1))::int
           LEFT JOIN traffic_edge b ON b.id = (path->>i)::int
           WHERE a.id IS NULL OR b.id IS NULL OR a.target_node_id <> b.source_node_id
       )
$$;

CREATE OR REPLACE VIEW verified_car_policy AS
    SELECT recipe, source_hash, rules
    FROM traffic_car_policy
    WHERE recipe ~ '^[0-9a-f]{64}$' AND source_hash ~ '^[0-9a-f]{64}$'
      AND rules->'publication'->>'recipe' = recipe
      AND rules->'publication'->>'source_hash' = source_hash
      AND EXISTS (SELECT 1 FROM vd_static)
      AND graph_hash = car_graph_hash()
      AND policy_hash = car_policy_hash(recipe, source_hash, graph_hash, rules)
      AND car_document_valid(rules);
