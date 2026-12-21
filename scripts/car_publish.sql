-- The fingerprint includes vd_static.snapped_road_class, which must already
-- have been computed against this graph by post_build_snap_vd.sql.
SELECT publish_car_policy(:'recipe', :'source_hash', rules) FROM _policy;
