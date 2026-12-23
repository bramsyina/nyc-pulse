"""Database migrations (Alembic) must build exactly the tables the models describe."""

import os

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import inspect

from nyc_pulse.db import Base, make_engine
from nyc_pulse.migrate import upgrade_database
from tests.conftest import reset_database


@pytest.fixture
def empty_database_url(tmp_path):
    url = os.environ.get("TEST_DATABASE_URL") or f"sqlite:///{(tmp_path / 'empty.db').as_posix()}"
    engine = make_engine(url)
    reset_database(engine)
    engine.dispose()
    return url


def differences(url):
    engine = make_engine(url)
    with engine.connect() as connection:
        found = compare_metadata(MigrationContext.configure(connection), Base.metadata)
    engine.dispose()
    return found


def test_migrations_match_the_models(empty_database_url):
    upgrade_database(empty_database_url)
    # If this fails, a model changed without a migration:
    #   alembic revision --autogenerate -m "what changed"
    assert differences(empty_database_url) == []


def test_running_migrations_twice_is_harmless(empty_database_url):
    upgrade_database(empty_database_url)
    upgrade_database(empty_database_url)
    assert differences(empty_database_url) == []


def test_a_week_2a_database_is_upgraded_in_place(empty_database_url):
    # Week 2a made its tables without migrations. Tables added since then
    # (by migration 0002 and later) didn't exist yet.
    added_later = {"last_trains", "map_layers", "bike_stations", "bike_status", "bike_snapshots", "bike_hourly", "source_data",
                   "events", "event_places", "bus_patterns", "bus_trips", "bus_stops",
                   "corridor_speeds", "corridor_months"}
    engine = make_engine(empty_database_url)
    Base.metadata.create_all(engine, tables=[t for t in Base.metadata.sorted_tables if t.name not in added_later])
    engine.dispose()

    upgrade_database(empty_database_url)

    engine = make_engine(empty_database_url)
    assert added_later <= set(inspect(engine).get_table_names())
    engine.dispose()
    assert differences(empty_database_url) == []
