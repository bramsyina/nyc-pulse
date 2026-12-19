"""Scheduled ("normal") gaps from a tiny hand-made timetable zip."""

import zipfile
from datetime import date

from nyc_pulse.fetcher.schedule import parse_clock, scheduled_gaps_from_zip

CALENDAR = """service_id,monday,tuesday,wednesday,thursday,friday,saturday,sunday,start_date,end_date
Weekday,1,1,1,1,1,0,0,20261101,20270515
Saturday,0,0,0,0,0,1,0,20261101,20270515
"""
TRIPS = """route_id,trip_id,service_id,trip_headsign,direction_id,shape_id
A,w1,Weekday,Inwood,0,
A,w2,Weekday,Inwood,0,
A,w3,Weekday,Inwood,0,
A,late1,Weekday,Inwood,0,
A,late2,Weekday,Inwood,0,
A,s1,Saturday,Inwood,0,
A,s2,Saturday,Inwood,0,
6X,x1,Weekday,Pelham,1,
6X,x2,Weekday,Pelham,1,
"""
STOP_TIMES = """trip_id,stop_id,arrival_time,departure_time,stop_sequence
w1,A27N,08:00:00,08:00:00,1
w2,A27N,08:06:00,08:06:00,1
w3,A27N,08:16:00,08:16:00,1
late1,A27N,23:50:00,23:50:00,1
late2,A27N,24:10:00,24:10:00,1
s1,A27N,08:00:00,08:00:00,1
s2,A27N,08:12:00,08:12:00,1
x1,601S,08:00:00,08:00:00,1
x2,601S,08:04:00,08:04:00,1
"""
FEED_INFO = """feed_publisher_name,feed_version
MTA,test-version
"""


def make_zip(tmp_path):
    path = tmp_path / "gtfs_subway.zip"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("calendar.txt", CALENDAR)
        archive.writestr("trips.txt", TRIPS)
        archive.writestr("stop_times.txt", STOP_TIMES)
        archive.writestr("feed_info.txt", FEED_INFO)
    return path


def gaps_by_key(tmp_path):
    version, rows = scheduled_gaps_from_zip(make_zip(tmp_path), date(2026, 12, 19))
    return version, {(r["line"], r["direction"], r["hour_of_week"]): r for r in rows}


def test_parse_clock_allows_hours_past_midnight():
    assert parse_clock("08:06:30") == 8 * 3600 + 6 * 60 + 30
    assert parse_clock("25:30:00") == 25 * 3600 + 30 * 60


def test_weekday_gaps_land_on_every_weekday(tmp_path):
    version, gaps = gaps_by_key(tmp_path)

    assert version == "test-version"
    monday_8am = gaps[("A", "N", 8)]
    assert monday_8am["gap_seconds"] == 8 * 60  # median of 6 and 10 minutes
    assert monday_8am["trains"] == 2
    assert gaps[("A", "N", 4 * 24 + 8)]["gap_seconds"] == 8 * 60  # Friday 8 AM too


def test_saturday_has_its_own_timetable(tmp_path):
    _, gaps = gaps_by_key(tmp_path)
    assert gaps[("A", "N", 5 * 24 + 8)]["gap_seconds"] == 12 * 60
    assert ("A", "N", 6 * 24 + 8) not in gaps  # no Sunday timetable in this zip


def test_trains_after_midnight_count_for_the_next_day(tmp_path):
    _, gaps = gaps_by_key(tmp_path)
    # Monday's 24:10 train is Tuesday 0:10, so its gap belongs to Tuesday hour 0.
    assert gaps[("A", "N", 1 * 24 + 0)]["gap_seconds"] == 20 * 60
    assert gaps[("A", "N", 5 * 24 + 0)]["gap_seconds"] == 20 * 60  # Friday night -> Saturday
    assert ("A", "N", 0) not in gaps  # Monday 0:xx would come from a Sunday timetable


def test_express_variant_counts_as_its_line(tmp_path):
    _, gaps = gaps_by_key(tmp_path)
    assert gaps[("6", "S", 8)]["gap_seconds"] == 4 * 60
