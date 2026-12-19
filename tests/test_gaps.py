"""Gaps now versus normal, the "worse than usual" verdict and the normal switch."""

from datetime import datetime, timedelta, timezone

from nyc_pulse import thresholds
from nyc_pulse.db import FetchRun, Headway, HourlyGap, ScheduledGap
from nyc_pulse.timeutil import hour_of_week
from nyc_pulse.web.gaps import Normal, gap_history, judge, line_gap_statuses, normals

NOW = datetime(2026, 12, 21, 15, 0, tzinfo=timezone.utc)  # Monday 10:00 AM in New York
HOW = hour_of_week(NOW - thresholds.RECENT_WINDOW / 2)  # Monday 9 AM


def test_hour_of_week_uses_new_york_time():
    assert hour_of_week(NOW) == 10
    # Monday 3:00 UTC is still Sunday 10 PM in New York.
    assert hour_of_week(datetime(2026, 12, 21, 3, 0, tzinfo=timezone.utc)) == 6 * 24 + 22


def test_judge_needs_enough_gaps():
    status = judge([600] * (thresholds.MIN_GAPS_FOR_VERDICT - 1), Normal(300, "schedule"))
    assert status.worse_than_usual is None
    assert status.recent_median == 600


def test_judge_flags_gaps_at_the_threshold():
    enough = thresholds.MIN_GAPS_FOR_VERDICT
    worse = judge([450] * enough, Normal(300, "schedule"))  # exactly 1.5x
    fine = judge([400] * enough, Normal(300, "schedule"))
    assert worse.worse_than_usual is True and worse.ratio == 1.5
    assert fine.worse_than_usual is False


def add_scheduled(session, line, how, north, south):
    for direction, seconds in (("N", north), ("S", south)):
        session.add(ScheduledGap(line=line, direction=direction, hour_of_week=how, gap_seconds=seconds,
                                 trains=10, feed_version="test", computed_at=NOW))


def test_normal_averages_both_directions(session_factory):
    with session_factory() as session:
        add_scheduled(session, "A", HOW, 240, 360)
        session.commit()
        result = normals(session, NOW, {HOW})
    assert result[("A", HOW)] == Normal(300, "schedule")


def add_history(session, line, how, weeks):
    for week in range(1, weeks + 1):
        hour_start = NOW.replace(hour=14) - timedelta(weeks=week)  # Monday 9 AM in earlier weeks
        assert hour_of_week(hour_start) == how
        for direction in "NS":
            session.add(HourlyGap(line=line, direction=direction, hour_start=hour_start, hour_of_week=how,
                                  train_count=8, median_gap_seconds=200 + week * 20, p90_gap_seconds=400))


def test_history_switch_falls_back_to_schedule_until_two_weeks(session_factory, monkeypatch):
    monkeypatch.setattr(thresholds, "NORMAL_SOURCE", "history")
    with session_factory() as session:
        add_scheduled(session, "A", HOW, 300, 300)
        add_scheduled(session, "C", HOW, 300, 300)
        add_history(session, "A", HOW, weeks=2)  # enough
        add_history(session, "C", HOW, weeks=1)  # not enough yet
        session.commit()
        result = normals(session, NOW, {HOW})

    assert result[("A", HOW)] == Normal(230, "history")  # median of 220 and 240
    assert result[("C", HOW)] == Normal(300, "schedule")


def add_watching(session, feed_id, start, end):
    moment = start
    while moment <= end:
        session.add(FetchRun(feed_id=feed_id, fetched_at=moment, ok=True))
        moment += timedelta(minutes=1)


def add_gaps(session, line, count, gap_seconds):
    for i in range(count):
        session.add(Headway(trip_uid=f"t{i}", stop_id="A27N", station_id="A27", line=line, direction="N",
                            arrived_at=NOW - timedelta(minutes=1 + i), gap_seconds=gap_seconds))


def test_line_is_worse_than_usual(session_factory):
    with session_factory() as session:
        add_scheduled(session, "A", HOW, 300, 300)
        add_watching(session, "gtfs-ace", NOW - timedelta(minutes=45), NOW)
        add_gaps(session, "A", 8, 600)  # trains every 10 minutes instead of 5
        session.commit()
        status = line_gap_statuses(session, NOW)["A"]

    assert status.recent_median == 600
    assert status.normal == Normal(300, "schedule")
    assert status.worse_than_usual is True


def test_no_verdict_right_after_the_fetcher_starts(session_factory):
    with session_factory() as session:
        add_scheduled(session, "A", HOW, 300, 300)
        add_watching(session, "gtfs-ace", NOW - timedelta(minutes=10), NOW)  # only 10 minutes
        add_gaps(session, "A", 8, 600)
        session.commit()
        status = line_gap_statuses(session, NOW)["A"]

    assert status.recent_median is None
    assert status.worse_than_usual is None


def test_gap_history_buckets_and_normal(session_factory):
    with session_factory() as session:
        add_scheduled(session, "A", HOW, 300, 300)
        add_gaps(session, "A", 8, 600)
        session.commit()
        bucket, points = gap_history(session, "A", NOW, hours=2)

    assert bucket == timedelta(minutes=15)
    assert len(points) == 9  # 2 hours of 15-minute buckets, plus the current one
    measured = [p for p in points if p.median_gap]
    assert measured and all(p.median_gap == 600 for p in measured)
    assert any(p.normal_gap == 300 for p in points)
