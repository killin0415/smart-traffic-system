"""The graph and rules are a single publication, not independently optional."""
from pathlib import Path

import psycopg2
import pytest
from testcontainers.postgres import PostgresContainer

ROOT = Path(__file__).resolve().parents[3]
SCHEMA = ROOT / "infra/init-db"
SCRIPTS = ROOT / "scripts"
pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def db():
    with (
        PostgresContainer("timescale/timescaledb-ha:pg14-all", driver=None) as pg,
        psycopg2.connect(pg.get_connection_url(driver=None)) as conn,
    ):
        with conn.cursor() as cur:
            for name in ("00-extensions", "02-road-network-tables", "03-vd-tables",
                         "06-default-maxspeed-fn", "07-car-routing"):
                cur.execute((SCHEMA / (name + ".sql")).read_text(encoding="utf-8"))
        conn.commit()
        yield conn


def seed(cur):
    cur.execute("""
        INSERT INTO traffic_node(id, latitude, longitude, geom) VALUES
          (1, 25, 121, ST_SetSRID(ST_MakePoint(121,25),4326)),
          (2, 25, 121.01, ST_SetSRID(ST_MakePoint(121.01,25),4326));
        INSERT INTO traffic_edge(id, source_node_id, target_node_id, length_km, geom)
        SELECT 5, 1, 2, 1, ST_MakeLine(a.geom,b.geom) FROM traffic_node a, traffic_node b
        WHERE a.id=1 AND b.id=2;
        INSERT INTO vd_static(vdid,latitude,longitude) VALUES ('existing',25,121);
        INSERT INTO speed_camera(id,latitude,longitude,speed_limit,nearest_edge_id) VALUES (20,25,121,50,5);
        SELECT publish_car_policy('test-recipe','test-source',
          '{"version":1,"inventory":[],"relations":[],"timed":[],"barriers":[]}'::jsonb);
    """)


@pytest.mark.parametrize("damage", [
    "DELETE FROM traffic_car_policy",
    "UPDATE traffic_car_policy SET rules = rules || '{\"barriers\":[[1,2]]}'::jsonb",
    "UPDATE traffic_car_policy SET source_hash='other-source'",
    "UPDATE traffic_edge SET target_node_id=1",
    "UPDATE traffic_node SET has_signal=TRUE",
])
def test_changed_rule_or_topology_invalidates_publication_even_with_same_counts(db, damage):
    try:
        with db.cursor() as cur:
            seed(cur)
            cur.execute("SELECT count(*) FROM verified_car_policy")
            assert cur.fetchone() == (1,)
            cur.execute(damage)
            cur.execute("SELECT count(*) FROM verified_car_policy")
            assert cur.fetchone() == (0,)
    finally:
        db.rollback()


def test_upgrade_rebinds_existing_camera_or_rolls_back_whole_import(db):
    try:
        with db.cursor() as cur:
            seed(cur)
            cur.execute("SAVEPOINT old_graph")
            cur.execute((SCRIPTS / "car_prepare.sql").read_text(encoding="utf-8"))
            cur.execute("ROLLBACK TO SAVEPOINT old_graph")
            cur.execute("SELECT nearest_edge_id FROM speed_camera")
            assert cur.fetchall() == [(5,)]
            cur.execute("SELECT vdid FROM vd_static")
            assert cur.fetchall() == [("existing",)]
            cur.execute("SELECT count(*) FROM verified_car_policy")
            assert cur.fetchone() == (1,)
            cur.execute((SCRIPTS / "car_prepare.sql").read_text(encoding="utf-8"))
            cur.execute("""
                INSERT INTO traffic_node(id, latitude, longitude, geom) VALUES
                  (3,25,121,ST_SetSRID(ST_MakePoint(121,25),4326)),
                  (4,25,121.1,ST_SetSRID(ST_MakePoint(121.1,25),4326));
                INSERT INTO traffic_edge(id,source_node_id,target_node_id,length_km,geom)
                SELECT 15,3,4,10,ST_MakeLine(a.geom,b.geom) FROM traffic_node a, traffic_node b
                WHERE a.id=3 AND b.id=4;
            """)
            cur.execute((SCRIPTS / "car_rebind.sql").read_text(encoding="utf-8"))
            cur.execute("SELECT id, nearest_edge_id FROM speed_camera")
            assert cur.fetchall() == [(20, 15)]
    finally:
        db.rollback()


@pytest.mark.parametrize("changes", [
    """UPDATE traffic_edge SET target_node_id=1;
       UPDATE traffic_car_policy SET graph_hash=car_graph_hash()""",
    """DELETE FROM traffic_car_policy; SELECT publish_car_policy('r','s',
       '{"version":1,"inventory":[7],"relations":[{"id":8}],"barriers":[],"timed":[]}')""",
    """DELETE FROM traffic_car_policy; SELECT publish_car_policy('r','s',
       '{"version":1,"inventory":[],"relations":[],"barriers":[[5,5]],"timed":[]}')""",
])
def test_policy_cannot_be_rebound_to_another_graph_or_publish_invalid_paths(db, changes):
    try:
        with db.cursor() as cur:
            seed(cur)
            cur.execute(changes)
            cur.execute("SELECT count(*) FROM verified_car_policy")
            assert cur.fetchone() == (0,)
    finally:
        db.rollback()
