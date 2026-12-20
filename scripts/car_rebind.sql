-- pg_restore scripts set search_path to the empty string.
SET LOCAL search_path = public;
ANALYZE traffic_node;
ANALYZE traffic_edge;
ANALYZE vd_static;

-- Use the old directed approach to break ties on two-way roads. Keep genuinely
-- distant cameras unsnapped rather than reassigning them to another district.
INSERT INTO speed_camera(id, latitude, longitude, direction, speed_limit, address, nearest_edge_id)
SELECT c.id, c.latitude, c.longitude, c.direction, c.speed_limit, c.address, nearest.id
FROM _old_cameras c
CROSS JOIN LATERAL (SELECT ST_SetSRID(ST_MakePoint(c.longitude,c.latitude),4326) AS pt) p
LEFT JOIN LATERAL (
    SELECT e.id FROM traffic_edge e
    WHERE e.geom && ST_Expand(p.pt, 0.0015)
      AND ST_DWithin(e.geom::geography, p.pt::geography, 100)
    ORDER BY ST_Distance(e.geom::geography, p.pt::geography),
             cos(ST_Azimuth(ST_StartPoint(e.geom), ST_EndPoint(e.geom)) - c.old_heading) DESC NULLS LAST,
             e.id
    LIMIT 1
) nearest ON true;

-- RESTART is transactional, unlike setval(). Snapshots contain no sequences.
DO $$
BEGIN
    EXECUTE format('ALTER SEQUENCE traffic_node_id_seq RESTART WITH %s',
                   COALESCE((SELECT max(id) FROM traffic_node), 0) + 1);
    EXECUTE format('ALTER SEQUENCE traffic_edge_id_seq RESTART WITH %s',
                   COALESCE((SELECT max(id) FROM traffic_edge), 0) + 1);
END $$;
