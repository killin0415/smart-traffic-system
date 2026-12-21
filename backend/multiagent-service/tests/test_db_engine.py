"""The shared engine must survive a database restart."""
from src.db import engine


def test_engine_checks_pooled_connections_before_use():
    # Without this, the first route request after a database restart fails.
    assert engine.pool._pre_ping is True
