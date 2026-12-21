""""No trains for 22 min": the wait since the last train."""

from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from nyc_pulse.db import FetchRun, LastTrain, ScheduledGap
from nyc_pulse.fetcher.history import update_last_trains
from nyc_pulse.timeutil import hour_of_week
from nyc_pulse.web.waits import is_night, line_waits, median_wait, service_hours, wait_limit
from tests.test_history import minutes, play_feed

NOW = datetime(2026, 12, 21, 15, 0, tzinfo=timezone.utc)  # Monday 10:00 AM in New York
NIGHT = datetime(2026, 12, 21, 8, 0, tzinfo=timezone.utc)  # Monday 3:00 AM in New York


def ago(n: float) -> datetime:
    return NOW - timedelta(minutes=n)


def test_limit_is_three_times_normal_but_at_least_15_minutes():
    assert wait_limit(240) == timedelta(minutes=15)  # 3 x 4 min = 12, raised to 15
    assert wait_limit(600) == timedelta(minutes=30)  # 3 x 10 min


def test_wait_is_the_median_over_platforms():
    assert median_wait([ago(5), ago(30), ago(40)], ago(60), NOW) == timedelta(minutes=30)
    # One platform that hasn't seen a train for ages doesn't decide it.
    assert median_wait([ago(2), ago(3), ago(300)], ago(600), NOW) == timedelta(minutes=3)


def test_wait_never_counts_from_before_we_could_see():
    # Fetcher started 10 minutes ago: we can't claim anyone waited 40 minutes.
    assert median_wait([ago(40), ago(45), ago(50)], ago(10), NOW) == timedelta(minutes=10)
    # No platform at all: the whole time since we could see is the wait.
    assert median_wait([], ago(25), NOW) == timedelta(minutes=25)


def hours_around(moment, before, after):
    return {hour_of_week(moment + timedelta(hours=h)) for h in range(-before, after + 1)}


def test_first_and_last_hour_of_service_are_not_judged():
    running, start = service_hours(hours_around(NOW, 4, 1), NOW)
    assert running and start == NOW - timedelta(hours=4)
    assert service_hours(hours_around(NOW, 0, 3), NOW) == (False, None)  # service just started
    assert service_hours(hours_around(NOW, 3, 0), NOW) == (False, None)  # last hour of service
    assert service_hours(set(), NOW) == (False, None)  # not running at all


def test_night_is_new_york_night():
    assert is_night(NIGHT)
    assert not is_night(NOW)


def add_line(session, line, feed, now, last_train_minutes, direction="N", gap_seconds=600):
    """A line the timetable runs all day, a fetcher that watched it for two hours,
    and one platform per entry in last_train_minutes."""
    for h in range(-25, 3):
        how = hour_of_week(now + timedelta(hours=h))
        if not session.scalar(select(ScheduledGap).where(ScheduledGap.line == line, ScheduledGap.direction == direction,
                                                         ScheduledGap.hour_of_week == how)):
            session.add(ScheduledGap(line=line, direction=direction, hour_of_week=how, gap_seconds=gap_seconds,
                                     trains=10, feed_version="test", computed_at=now))
    if not session.scalar(select(FetchRun).where(FetchRun.feed_id == feed)):
        for m in range(120, -1, -1):  # oldest first, like the real fetcher
            session.add(FetchRun(feed_id=feed, fetched_at=now - timedelta(minutes=m), ok=True))
    for i, m in enumerate(last_train_minutes):
        session.add(LastTrain(line=line, stop_id=f"X{i:02}{direction}", direction=direction,
                              arrived_at=now - timedelta(minutes=m)))
    session.flush()


def test_a_stuck_line_is_flagged(session_factory):
    with session_factory() as session:
        add_line(session, "A", "gtfs-ace", NOW, [38, 40, 41, 44])  # nothing for 40 minutes
        add_line(session, "A", "gtfs-ace", NOW, [2, 6, 9], direction="S")  # the other way is fine
        add_line(session, "L", "gtfs-l", NOW, [1, 3, 4], gap_seconds=240)
        session.commit()
        waits = line_waits(session, NOW)

    north, south = waits["A"]
    assert (north.direction, north.too_long, north.minutes) == ("N", True, 40)
    assert north.limit == timedelta(minutes=30)
    assert (south.direction, south.too_long) == ("S", False)
    assert [w.too_long for w in waits["L"]] == [False]


def test_a_fully_suspended_line_is_flagged(session_factory):
    # No train anywhere in the last hours: the wait runs since we started watching.
    with session_factory() as session:
        add_line(session, "G", "gtfs-g", NOW, [])
        session.commit()
        (wait,) = line_waits(session, NOW)["G"]
    assert wait.too_long and wait.minutes == 120


def test_never_flagged_at_night(session_factory):
    with session_factory() as session:
        add_line(session, "A", "gtfs-ace", NIGHT, [50, 55, 60])
        session.commit()
        (wait,) = line_waits(session, NIGHT)["A"]
    assert wait.minutes == 55 and not wait.too_long


def test_lines_the_timetable_does_not_run_are_left_out(session_factory):
    with session_factory() as session:
        add_line(session, "A", "gtfs-ace", NOW, [50])
        session.query(ScheduledGap).filter(ScheduledGap.hour_of_week == hour_of_week(NOW)).delete()
        session.commit()
        assert line_waits(session, NOW) == {}


def test_lines_without_live_data_are_left_out(session_factory):
    with session_factory() as session:
        add_line(session, "A", "gtfs-ace", NOW, [50])
        session.commit()
        # Two hours later the fetcher has been off all that time.
        assert line_waits(session, NOW + timedelta(hours=2)) == {}


def test_fetcher_remembers_the_last_train_per_platform(session_factory):
    play_feed(session_factory)  # three L trains at L03N, one at L02N (see test_history)
    with session_factory() as session:
        # The fetcher runs this every minute; the 15-minute window only has to
        # cover the latest arrivals, older rows stay as they are.
        update_last_trains(session, minutes(10))
        update_last_trains(session, minutes(20))
        rows = session.execute(select(LastTrain.stop_id, LastTrain.arrived_at).order_by(LastTrain.stop_id)).all()
    assert rows == [("L02N", minutes(4)), ("L03N", minutes(16))]


def test_board_line_page_and_api_show_a_stuck_line(session_factory, make_app):
    with session_factory() as session:
        add_line(session, "A", "gtfs-ace", NOW, [38, 40, 41, 44])
        session.commit()
    client = make_app(NOW).test_client()

    assert "NO TRAINS 40 MIN" in client.get("/board").get_data(as_text=True)
    assert "NO TRAINS FOR 40 MIN" in client.get("/lines/A").get_data(as_text=True)
    line_a = next(line for line in client.get("/api/lines").json["lines"] if line["id"] == "A")
    assert line_a["no_trains_too_long"] is True
    assert line_a["waits"][0] == {
        "direction": "N", "toward": None, "seconds_since_last_train": 2430,  # median of 38, 40, 41, 44 min
        "normal_gap_seconds": 600, "limit_seconds": 1800, "too_long": True,
    }
