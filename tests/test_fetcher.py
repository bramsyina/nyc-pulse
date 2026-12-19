import requests
from sqlalchemy import select

from nyc_pulse.db import FetchRun
from nyc_pulse.fetcher.run import run_cycle, summary_line
from nyc_pulse.lines import FEEDS
from tests.conftest import FEED_TIME, fixture_bytes

FEED_ID_BY_URL = {url: feed_id for feed_id, url in FEEDS.items()}


def offline_download(url: str) -> bytes:
    """Stands in for the network: serve the saved fixture, but the G feed is down."""
    feed_id = FEED_ID_BY_URL[url]
    if feed_id == "gtfs-g":
        raise requests.Timeout("MTA did not answer")
    return fixture_bytes(feed_id)


def test_one_feed_down_does_not_stop_the_others(session_factory):
    result = run_cycle(session_factory, download=offline_download, now=FEED_TIME)

    assert result.feeds_ok == len(FEEDS) - 1
    assert result.failures == {"gtfs-g": "Timeout"}
    assert result.trips > 400

    with session_factory() as session:
        runs = {run.feed_id: run for run in session.scalars(select(FetchRun))}
    assert len(runs) == len(FEEDS)
    assert runs["gtfs-g"].ok is False
    assert runs["gtfs-ace"].ok is True


def test_summary_line_uses_new_york_time(session_factory):
    result = run_cycle(session_factory, download=offline_download, now=FEED_TIME)
    line = summary_line(result, 1.23, FEED_TIME)

    assert line.startswith("09:00:20 NY")  # 14:00:20 UTC is 9:00:20 AM in New York
    assert "7/8 feeds ok" in line
    assert "failed: gtfs-g (Timeout)" in line
