"""Shared test helpers. All tests run offline on saved feeds in tests/fixtures/.

The fixtures are real MTA feeds saved on 19 Dec 2026 at about 14:00 UTC
(9:00 AM in New York, a Saturday).
"""

from datetime import datetime, timezone
from pathlib import Path

import pytest

from nyc_pulse.db import make_engine, make_session_factory
from nyc_pulse.fetcher.parse import parse_feed
from nyc_pulse.fetcher.store import save_feed
from nyc_pulse.lines import FEEDS

FIXTURES = Path(__file__).parent / "fixtures"

# A moment just after all fixture feeds were built. Tests use it as "now".
FEED_TIME = datetime(2026, 12, 19, 14, 0, 20, tzinfo=timezone.utc)


def fixture_bytes(feed_id: str) -> bytes:
    return (FIXTURES / f"{feed_id}.pb").read_bytes()


@pytest.fixture
def database_url(tmp_path):
    return f"sqlite:///{(tmp_path / 'test.db').as_posix()}"


@pytest.fixture
def session_factory(database_url):
    return make_session_factory(make_engine(database_url))


@pytest.fixture
def loaded_session_factory(session_factory):
    """A database holding all 8 fixture feeds, fetched at FEED_TIME."""
    with session_factory() as session:
        for feed_id in FEEDS:
            save_feed(session, parse_feed(feed_id, fixture_bytes(feed_id)), FEED_TIME)
    return session_factory
