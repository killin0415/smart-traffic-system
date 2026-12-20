-- Input files are client-local. Run after car_prepare.sql, in the same transaction.
CREATE TEMP TABLE _nodes (id int, osm_id bigint, lat double precision, lon double precision) ON COMMIT DROP;
\copy _nodes FROM 'nodes.csv' CSV
INSERT INTO traffic_node(id, osm_node_id, latitude, longitude, geom)
SELECT id, osm_id, lat, lon, ST_SetSRID(ST_MakePoint(lon, lat), 4326) FROM _nodes;

CREATE TEMP TABLE _edges (
    id int, src int, dst int, osm_id bigint, forward boolean, name text, class text,
    speed int, oneway boolean, geom geometry(LineString,4326)
) ON COMMIT DROP;
\copy _edges FROM 'edges.csv' CSV
INSERT INTO traffic_edge(id,source_node_id,target_node_id,osm_way_id,osm_forward,
                         road_name,length_km,road_class,max_speed_kmh,oneway,geom)
SELECT id, src, dst, osm_id, forward, name, ST_Length(geom::geography) / 1000.0,
       class, COALESCE(speed, default_maxspeed(class)), oneway, geom FROM _edges;

CREATE TEMP TABLE _signal_points (lat double precision, lon double precision) ON COMMIT DROP;
\copy _signal_points FROM 'signals.csv' CSV
CREATE TEMP TABLE _signals ON COMMIT DROP AS
    SELECT ST_SetSRID(ST_MakePoint(lon, lat),4326)::geography AS geog FROM _signal_points;
CREATE INDEX ON _signals USING GIST (geog);
ANALYZE _signals;
UPDATE traffic_node n SET has_signal = true WHERE EXISTS
    (SELECT 1 FROM _signals s WHERE ST_DWithin(s.geog, n.geom::geography, 30));

CREATE TEMP TABLE _vd (
    vdid text, link_id text, road_name text, road_class text, bidirectional boolean,
    bearing text, lat double precision, lon double precision
) ON COMMIT DROP;
\copy _vd FROM 'vd.csv' CSV
INSERT INTO vd_static(vdid,link_id,road_name,road_class,bidirectional,bearing,latitude,longitude,geom)
SELECT vdid,link_id,road_name,road_class,bidirectional,bearing,lat,lon,
       ST_SetSRID(ST_MakePoint(lon, lat),4326) FROM _vd;
ANALYZE traffic_edge;

CREATE TEMP TABLE _policy (rules jsonb NOT NULL) ON COMMIT DROP;
\copy _policy FROM 'policy.csv' CSV
SELECT publish_car_policy(:'recipe', :'source_hash', rules) FROM _policy;
