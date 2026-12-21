-- Run only inside the publication transaction. Keep the original observations,
-- including their IDs, even if the application image has no camera CSV.
LOCK TABLE traffic_node, traffic_edge, traffic_car_policy, speed_camera, vd_static
    IN ACCESS EXCLUSIVE MODE;
CREATE TEMP TABLE _old_cameras ON COMMIT DROP AS
SELECT c.*, ST_Azimuth(a.geom, b.geom) AS old_heading
FROM speed_camera c
LEFT JOIN traffic_edge e ON e.id = c.nearest_edge_id
LEFT JOIN traffic_node a ON a.id = e.source_node_id
LEFT JOIN traffic_node b ON b.id = e.target_node_id;
TRUNCATE traffic_node, traffic_edge, speed_camera, traffic_car_policy, vd_static;
