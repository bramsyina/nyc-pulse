"""Settled arrivals, gaps, the hourly summary and cleanup.

The main test plays a small, made-up L line for 20 minutes: three trains pass
one platform 7 minutes apart, and one trip is cancelled before it arrives.
"""

from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select

from nyc_pulse.db import FetchRun, Headway, HourlyGap, StopArrival, Trip
from nyc_pulse.fetcher.history import (
    SettledArrival,
    delete_old_data,
    gaps_between,
    settled_arrivals,
    update_headways,
    update_hourly_summary,
    watched_periods,
    watched_throughout,
)
from nyc_pulse.fetcher.parse import ParsedArrival, ParsedFeed, ParsedTrip
from nyc_pulse.fetcher.store import save_feed

T0 = datetime(2026, 12, 21, 15, 0, tzinfo=timezone.utc)  # Monday 10:00 AM in New York


def minutes(n: float) -> datetime:
    return T0 + timedelta(minutes=n)


def trip(uid: str) -> ParsedTrip:
    return ParsedTrip(uid=uid, trip_id=uid, train_id=None, route_id="L", line="L", direction="N",
                      headsign="8 Av", final_station_id="L01", start_date="20261221", underway=True, assigned=True)


# (trip, platform, predicted arrival in minutes after T0)
SCHEDULE = [
    ("A1", "L03N", 2), ("A1", "L02N", 4),
    ("A2", "L03N", 9),
    ("A3", "L03N", 16),
    ("X", "L03N", 30),  # cancelled at minute 5, long before it was due
]


def feed_at(minute: int) -> ParsedFeed:
    """What the feed would say at this minute: stops a train has left are gone."""
    arrivals = [
        ParsedArrival(trip_uid=uid, stop_id=stop, station_id=stop[:-1], line="L", direction="N", arrival_time=minutes(due))
        for uid, stop, due in SCHEDULE
        if due > minute and not (uid == "X" and minute >= 5)
    ]
    uids = sorted({a.trip_uid for a in arrivals})
    return ParsedFeed(feed_id="gtfs-l", feed_timestamp=minutes(minute), trips=[trip(u) for u in uids], arrivals=arrivals)


def play_feed(session_factory, until_minute: int = 20):
    with session_factory() as session:
        for minute in range(until_minute + 1):
            save_feed(session, feed_at(minute), minutes(minute))


def test_only_arrivals_that_really_happened_are_settled(session_factory):
    play_feed(session_factory)
    with session_factory() as session:
        settled = settled_arrivals(session, minutes(-60), minutes(20))

    found = {(a.trip_uid, a.stop_id) for a in settled}
    assert found == {("A1", "L03N"), ("A1", "L02N"), ("A2", "L03N"), ("A3", "L03N")}  # not the cancelled X


def test_headways_are_the_gaps_between_trains(session_factory):
    play_feed(session_factory)
    with session_factory() as session:
        written = update_headways(session, minutes(20))
        gaps = session.execute(select(Headway.trip_uid, Headway.gap_seconds).order_by(Headway.arrived_at)).all()

    assert written == 2
    assert gaps == [("A2", 7 * 60), ("A3", 7 * 60)]


def test_hourly_summary(session_factory):
    play_feed(session_factory)
    with session_factory() as session:
        update_headways(session, minutes(20))
        update_hourly_summary(session, minutes(20))
        summary = session.scalars(select(HourlyGap)).one()

    assert (summary.line, summary.direction) == ("L", "N")
    assert summary.hour_start == T0
    assert summary.hour_of_week == 10  # Monday 10 AM in New York
    assert summary.train_count == 2
    assert summary.median_gap_seconds == 420
    assert summary.p90_gap_seconds == 420


def test_running_twice_does_not_duplicate(session_factory):
    play_feed(session_factory)
    with session_factory() as session:
        update_headways(session, minutes(20))
        update_headways(session, minutes(20))
        assert session.scalar(select(func.count()).select_from(Headway)) == 2


def arrival(uid: str, minute: float) -> SettledArrival:
    return SettledArrival(feed_id="gtfs-l", trip_uid=uid, stop_id="L03N", station_id="L03",
                          line="L", direction="N", arrived_at=minutes(minute))


def test_same_train_listed_twice_is_not_a_gap():
    watched = {"gtfs-l": [(minutes(-10), minutes(30))]}
    pairs = gaps_between([arrival("a", 0), arrival("b", 5), arrival("b2", 5.1), arrival("c", 12)], watched)
    assert [(a.trip_uid, gap) for a, gap in pairs] == [("b", 300), ("c", 420)]


def test_no_gap_across_a_pause_in_fetching():
    # We watched until minute 3 and again from minute 40: the gap from the
    # train at 0 to the one at 45 is our outage, not a 45-minute wait.
    watched = {"gtfs-l": [(minutes(-10), minutes(3)), (minutes(40), minutes(60))]}
    pairs = gaps_between([arrival("a", 0), arrival("b", 45), arrival("c", 50)], watched)
    assert [(a.trip_uid, gap) for a, gap in pairs] == [("c", 300)]


def test_watched_periods_split_at_long_pauses():
    fetches = [minutes(m) for m in [0, 1, 2, 3, 10, 11]]
    assert watched_periods(fetches) == [(minutes(0), minutes(3)), (minutes(10), minutes(11))]
    periods = watched_periods(fetches)
    assert watched_throughout(periods, minutes(0), minutes(3))
    assert not watched_throughout(periods, minutes(1), minutes(10))


def test_old_rows_are_deleted_and_recent_ones_kept(session_factory):
    play_feed(session_factory)
    with session_factory() as session:
        update_headways(session, minutes(20))
        assert delete_old_data(session, minutes(30)) == 0  # everything is fresh

        deleted = delete_old_data(session, minutes(20) + timedelta(days=8))
        assert deleted > 0
        for model in (StopArrival, Trip, FetchRun, Headway):
            assert session.scalar(select(func.count()).select_from(model)) == 0
