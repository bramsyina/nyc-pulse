"""Shared test helpers. All tests run offline on saved feeds in tests/fixtures/.

The subway fixtures are real MTA feeds saved on 19 Dec 2026 at about
14:00 UTC (9:00 AM in New York, a Saturday). subway-alerts.json is a trimmed
copy of the real service alerts feed from about 15:00 UTC the same day.

By default every test gets a fresh SQLite file. Set TEST_DATABASE_URL to a
PostgreSQL database to run the same tests there (GitHub Actions does both).
Careful: the tests drop and recreate every table in that database.
"""

import json
import os
from datetime import datetime, timezone
from pathlib import Path

import pytest

from nyc_pulse.db import Base, make_engine, make_session_factory
from nyc_pulse.fetcher.parse import parse_feed
from nyc_pulse.fetcher.service_alerts import parse_service_alerts, save_service_alerts
from nyc_pulse.fetcher.store import save_feed
from nyc_pulse.lines import FEEDS
from nyc_pulse.web import create_app

FIXTURES = Path(__file__).parent / "fixtures"

# A moment just after all subway fixture feeds were built. Tests use it as "now".
FEED_TIME = datetime(2026, 12, 19, 14, 0, 20, tzinfo=timezone.utc)
# The service alerts fixture was built at 15:00:06 UTC.
ALERTS_TIME = datetime(2026, 12, 19, 15, 0, 6, tzinfo=timezone.utc)


def fixture_bytes(feed_id: str) -> bytes:
    return (FIXTURES / f"{feed_id}.pb").read_bytes()


def alerts_fixture() -> dict:
    return json.loads((FIXTURES / "subway-alerts.json").read_text(encoding="utf-8"))


# Parsing is pure, so each fixture is parsed once for the whole test run.
_parsed = {}


def parsed_fixture(feed_id: str):
    if feed_id not in _parsed:
        _parsed[feed_id] = parse_feed(feed_id, fixture_bytes(feed_id))
    return _parsed[feed_id]


@pytest.fixture
def database_url(tmp_path):
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        return f"sqlite:///{(tmp_path / 'test.db').as_posix()}"
    # PostgreSQL: start every test from empty tables.
    engine = make_engine(url)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    engine.dispose()
    return url


@pytest.fixture
def session_factory(database_url):
    engine = make_engine(database_url)
    yield make_session_factory(engine)
    engine.dispose()


@pytest.fixture
def loaded_session_factory(session_factory):
    """A database holding all 8 subway fixture feeds, fetched at FEED_TIME."""
    with session_factory() as session:
        for feed_id in FEEDS:
            save_feed(session, parsed_fixture(feed_id), FEED_TIME)
    return session_factory


@pytest.fixture
def make_app(database_url):
    """Build the web app on the test database with a fixed clock."""
    apps = []

    def build(clock_time=FEED_TIME):
        app = create_app(database_url, clock=lambda: clock_time)
        apps.append(app)
        return app

    yield build
    for app in apps:
        app.config["SESSION_FACTORY"].kw["bind"].dispose()


def save_alerts_fixture(session_factory, fetched_at=ALERTS_TIME):
    feed_timestamp, alerts = parse_service_alerts(alerts_fixture())
    with session_factory() as session:
        save_service_alerts(session, alerts, fetched_at, feed_timestamp)
    return alerts
