-- Both the restore and the fresh import must reach this gate BEFORE COMMIT.
SET LOCAL search_path = public;
SELECT EXISTS (
    SELECT 1 FROM verified_car_policy
    WHERE recipe = :'recipe' AND source_hash = :'source_hash'
      AND jsonb_array_length(rules->'inventory') = :inventory
      AND (SELECT count(*) FROM traffic_node) >= :min_nodes
      AND (:fast = 0 OR ((SELECT count(*) FROM traffic_node) = :nodes
        AND (SELECT count(*) FROM traffic_edge) = :edges
        AND (SELECT count(*) FROM vd_static) = :vd))
      AND EXISTS (SELECT 1 FROM traffic_edge)
      AND EXISTS (SELECT 1 FROM vd_static)
      AND NOT EXISTS (
          SELECT 1 FROM traffic_edge e
          JOIN traffic_node a ON a.id = e.source_node_id
          JOIN traffic_node b ON b.id = e.target_node_id
          WHERE e.osm_way_id IS NULL OR e.osm_forward IS NULL OR e.geom IS NULL
             OR a.osm_node_id IS NULL OR b.osm_node_id IS NULL OR e.length_km <= 0
             OR a.geom IS NULL OR b.geom IS NULL OR ST_IsEmpty(e.geom)
             OR NOT ST_Equals(ST_StartPoint(e.geom), a.geom)
             OR NOT ST_Equals(ST_EndPoint(e.geom), b.geom)
      )
) AS verified \gset
\if :verified
    SELECT count(*) AS nodes, (SELECT count(*) FROM traffic_edge) AS edges,
        (SELECT count(*) FROM vd_static) AS stations,
        (SELECT jsonb_array_length(rules->'inventory') FROM traffic_car_policy) AS restrictions
    FROM traffic_node;
\else
    DO $$ BEGIN RAISE EXCEPTION 'car graph verification failed; refusing to publish'; END $$;
\endif
