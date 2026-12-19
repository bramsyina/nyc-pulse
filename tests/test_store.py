from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import func, select

from nyc_pulse.db import Alert, FetchRun, StopArrival, Trip
from nyc_pulse.fetcher.parse import parse_feed
from nyc_pulse.fetcher.store import record_failed_run, save_feed
from tests.conftest import FEED_TIME, fixture_bytes


def count(session, model):
    return session.scalar(select(func.count()).select_from(model))


def test_save_feed_stores_trips_arrivals_and_alerts(session_factory):
    parsed = parse_feed("gtfs", fixture_bytes("gtfs"))
    with session_factory() as session:
        run = save_feed(session, parsed, FEED_TIME)

        assert run.ok and run.feed_id == "gtfs"
        assert run.trip_count == len(parsed.trips)
        assert count(session, Trip) == len(parsed.trips)
        assert count(session, StopArrival) == len(parsed.arrivals)
        assert count(session, Alert) == 1


def test_saving_again_updates_rows_instead_of_copying_them(session_factory):
    parsed = parse_feed("gtfs-l", fixture_bytes("gtfs-l"))
    later = FEED_TIME + timedelta(minutes=1)
    with session_factory() as session:
        first_run = save_feed(session, parsed, FEED_TIME)
        second_run = save_feed(session, parsed, later)

        assert count(session, Trip) == len(parsed.trips)
        assert count(session, StopArrival) == len(parsed.arrivals)

        trip = session.get(Trip, parsed.trips[0].uid)
        assert trip.first_seen_at == FEED_TIME  # kept from the first time
        assert trip.last_seen_at == later  # moved forward
        assert trip.last_seen_run_id == second_run.id != first_run.id


def test_times_come_back_from_the_database_as_utc(session_factory):
    parsed = parse_feed("gtfs-si", fixture_bytes("gtfs-si"))
    expected = parsed.arrivals[0]
    with session_factory() as session:
        save_feed(session, parsed, FEED_TIME)
        stored = session.scalars(
            select(StopArrival).where(
                StopArrival.trip_uid == expected.trip_uid, StopArrival.stop_id == expected.stop_id
            )
        ).one()

    assert stored.arrival_time.tzinfo == timezone.utc
    assert stored.arrival_time == expected.arrival_time


def test_naive_datetimes_are_refused(session_factory):
    with session_factory() as session:
        with pytest.raises(Exception, match="timezone-aware"):
            record_failed_run(session, "gtfs", datetime(2026, 12, 19, 9, 0), "boom")


def test_failed_run_is_recorded(session_factory):
    with session_factory() as session:
        record_failed_run(session, "gtfs-g", FEED_TIME, "Timeout: too slow")
        run = session.scalars(select(FetchRun)).one()

    assert run.ok is False
    assert run.feed_id == "gtfs-g"
    assert "Timeout" in run.error
