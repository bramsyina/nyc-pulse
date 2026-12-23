"""Speeds on the corridors: the fair official comparison, and our own measurement."""

import random
from datetime import date, datetime, timedelta, timezone

import numpy as np
import pytest
from sqlalchemy import select

from nyc_pulse.buses import speeds
from nyc_pulse.buses.measure import CorridorPaper, Zone, add_up, mph
from nyc_pulse.buses.paths import CITY, Path, pack
from nyc_pulse.buses.speeds import Pair, Row, pair_month, read_rows, total, verdict
from nyc_pulse.buses.tracking import Step
from nyc_pulse.db import BusPattern, CorridorMonth, CorridorSpeed
from nyc_pulse.fetcher import corridors
from nyc_pulse.fetcher.corridors import NewMonths, OwnSpeeds, delete_old_corridor_speeds

NOW = datetime(2026, 12, 23, 17, 40, tzinfo=timezone.utc)
STRETCH = ("B1", "a", "b")


def line(*points):
    """A line through points given in meters east and north of the middle of the city."""
    return [[CITY.lon0 + x / CITY.mx, CITY.lat0 + y / CITY.my] for x, y in points]


def row(hour=8, minutes=10.0, trips=100, day="Monday", stretch=STRETCH, miles=1.0):
    return Row(stretch, "Brooklyn", day, hour, miles, minutes, trips)


# --- reading the state's file


HEADER = ",".join(f'"{c}"' for c in speeds.COLUMNS)


def test_reading_leaves_out_express_buses_broken_rows_and_impossible_speeds():
    text = "\n".join([
        HEADER,
        '"Monday","8","B44+","N","Brooklyn","SBS","1","2","1.0","10.0","40"',
        '"Monday","8","Q06","N","Queens","Local","1","2","1.0","10.0","40"',
        '"Monday","8","BXM1","N","Bronx","Express","1","2","1.0","10.0","40"',
        '"Monday","8","B1","N","Brooklyn","Local","1","2","1.0","0","40"',
        '"Monday","8","B1","N","Brooklyn","Local","1","2","1.0","oops","40"',
        '"Monday","8","B1","N","Brooklyn","Local","1","2","1.0","1.0","40"',  # 60 mph
        '"Sunday","8","B1","N","Brooklyn","Local","1","2","1.0","10.0","40"',
        '"Monday","22","B1","N","Brooklyn","Local","1","2","1.0","10.0","40"',
    ])
    assert [r.stretch[0] for r in read_rows(text)] == ["B44+", "Q6"]


def test_questions_to_the_state_are_small_and_exact():
    question = speeds.query(2026, 9, "Friday", 7)
    assert question["$where"] == "timestamp='2026-09-01T07:00:00.000' and day_of_week='Friday'"
    assert "average_travel_time" in question["$select"]


# --- a fair comparison


def test_more_buses_at_a_fast_hour_do_not_look_like_faster_buses():
    """Every hour is exactly as fast as last year; there are just more buses at the fast hour."""
    before = [row(hour=8, minutes=12, trips=100), row(hour=18, minutes=6, trips=100)]
    now = [row(hour=8, minutes=12, trips=100), row(hour=18, minutes=6, trips=900)]
    pair = pair_month(before, now, set())[STRETCH]
    assert pair.change == pytest.approx(0)
    assert (pair.trips_before, pair.trips_now) == (200, 1000)


def test_only_hours_and_days_that_both_years_have_count():
    before = [row(hour=8), row(hour=9, minutes=5), row(hour=8, day="Tuesday", minutes=5)]
    now = [row(hour=8, minutes=8), row(hour=10, minutes=5)]
    pair = pair_month(before, now, set())[STRETCH]
    assert pair.cells == 1
    assert pair.before == pytest.approx(6.0)
    assert pair.now == pytest.approx(7.5)
    assert pair.change == pytest.approx(25.0)


def test_busy_hours_weigh_more_than_quiet_ones():
    before = [row(hour=8, minutes=10, trips=900), row(hour=9, minutes=10, trips=100)]
    now = [row(hour=8, minutes=10, trips=900), row(hour=9, minutes=5, trips=100)]
    assert pair_month(before, now, set())[STRETCH].change == pytest.approx(100 / 95 * 100 - 100)


def test_weekdays_with_a_public_holiday_are_left_out_in_both_years():
    assert speeds.holiday_weekdays(9, (2025, 2026)) == {"Monday"}  # Labor Day
    assert speeds.holiday_weekdays(10, (2025, 2026)) == {"Monday"}  # Columbus Day
    assert speeds.holiday_weekdays(8, (2025, 2026)) == set()
    # Election Day (Tue), Veterans Day (Tue in 2025, Wed in 2026) and Thanksgiving (Thu)
    assert speeds.holiday_weekdays(11, (2025, 2026)) == {"Tuesday", "Wednesday", "Thursday"}
    assert date(2026, 7, 3) in speeds.public_holidays(2026)  # July 4 is a Saturday: observed on Friday
    days = [row(day="Monday"), row(day="Friday")]
    assert pair_month(days, days, {"Monday"})[STRETCH].cells == 1


def months(*trips):
    return [Pair(miles=t, minutes_before=t * 10, minutes_now=t * 9, trips_before=t, trips_now=t, cells=5 if t else 0) for t in trips]


def test_too_early_to_tell():
    assert verdict(months(5000, 5000, 5000, 5000), 0.9) == "ok"
    assert verdict(months(5000, 5000, 5000, 0), 0.9) == "ok"
    assert verdict(months(5000, 5000, 0, 0), 0.9) == "too early"
    assert verdict(months(5000, 5000, 400, 400), 0.9) == "too early"  # too few buses to count a month
    assert verdict(months(5000, 5000, 5000, 5000), 0.4) == "too little covered"
    assert verdict(months(0, 0, 0, 0), 0.0) == "no data"


def test_a_change_is_only_clear_when_it_is_big_enough_and_every_month_agrees():
    def year(*changes):
        return [Pair(1000, 1000, 1000 / (1 + c / 100), 1000, 1000, 5) for c in changes]

    assert speeds.direction(year(4, 5, 3, 6)) == "faster"
    assert speeds.direction(year(-4, -5, -3, -6)) == "slower"
    assert speeds.direction(year(9, 9, 9, -1)) == "no clear change"
    assert speeds.direction(year(1, 1, 1, 1)) == "no clear change"
    assert speeds.direction([]) == "no clear change"


def test_an_empty_total_has_no_speed_instead_of_an_error():
    assert (total([]).before, total([]).now, total([]).change) == (0, 0, 0)


# --- which stretch belongs to which corridor


def test_a_stretch_belongs_to_the_corridor_it_lies_on_not_the_one_it_crosses():
    avenue = [line((0, 0), (0, 2000))]
    street = [line((-1000, 1000), (1000, 1000))]
    near = {1: speeds.NearLines(avenue), 2: speeds.NearLines(street)}
    shares = speeds.shares_on(line((5, 200), (5, 1800)), near)
    assert shares[1] == pytest.approx(1.0)
    assert shares[2] < 0.1
    assert speeds.shares_on(line((90, 200), (90, 1800)), {1: near[1]}) == {}  # the next street over


def test_coverage_counts_how_much_of_the_corridor_is_measured():
    corridor = [line((0, 0), (0, 2000))]
    assert speeds.coverage(corridor, []) == 0
    assert speeds.coverage(corridor, [line((0, 0), (0, 1000))]) == pytest.approx(0.52, abs=0.03)
    pieces = {("B1", "a", "b"): line((0, 0), (0, 1000)), ("B2", "a", "c"): line((0, 0), (0, 3000))}
    # The B1 alone covers too little, so the B2, which runs on past the corridor, may help: and we say so.
    chosen, covered, partly = speeds.choose_stretches(corridor, {("B1", "a", "b"): 1.0, ("B2", "a", "c"): 0.66}, pieces)
    assert (len(chosen), covered, partly) == (2, 1.0, True)


# --- our own measurement


PAPER = CorridorPaper([{"id": 7, "lines": [line((0, 0), (0, 3000))]}])


def test_a_bus_path_counts_only_where_it_follows_the_corridor():
    along = Path(line((-800, 500), (0, 500), (0, 2500), (900, 2500)))
    [zone] = PAPER.zones(along)
    assert (zone.corridor, zone.start, zone.end) == (7, pytest.approx(800, abs=45), pytest.approx(2800, abs=45))
    assert PAPER.zones(Path(line((-800, 500), (900, 500)))) == []  # it only crosses


def test_waiting_at_the_first_and_last_stop_is_not_slow_traffic():
    [zone] = PAPER.zones(Path(line((0, 0), (0, 3000))))
    assert (zone.start, zone.end) == (150, pytest.approx(2850))


def test_a_step_counts_for_the_part_inside_the_corridor():
    zones = {1: [Zone(7, 1000, 2000)]}
    driven = add_up([Step(1, 900, 1100, 20), Step(1, 1500, 1500, 30), Step(1, 2100, 2300, 20), Step(2, 0, 100, 10)], lambda p: zones.get(p, ()))
    assert (driven[7].meters, driven[7].seconds, driven[7].steps) == (100, 40, 2)


def test_gps_noise_and_red_lights_do_not_change_the_speed():
    """30 buses drive 4 m/s, stand still for a minute now and then, and every position is up to 15 m off."""
    noise = random.Random(4)
    steps, meters, seconds = [], 0, 0
    for _ in range(30):
        real, seen = 200.0, 200.0
        while real < 2700:
            driven = 0 if noise.random() < 0.2 else 120
            real += driven
            now_seen = real + noise.uniform(-15, 15)
            steps.append(Step(1, seen, now_seen, 30))
            seen, meters, seconds = now_seen, meters + driven, seconds + 30
    result = add_up(steps, lambda _: [Zone(7, 0, 3000)])[7]
    assert mph(result.meters, result.seconds) == pytest.approx(mph(meters, seconds), rel=0.01)


def test_the_speed_is_never_negative_or_a_division_by_zero():
    assert mph(-5, 30) == 0
    assert mph(0, 0) == 0


@pytest.fixture
def one_corridor(monkeypatch, session_factory):
    monkeypatch.setattr(corridors, "all_corridors", lambda: [{"id": 7, "lines": [line((0, 0), (0, 3000))]}])
    path = Path(line((0, 0), (0, 3000)))
    with session_factory() as session:
        for number, route in ((1, "B1"), (2, "BM1")):
            session.add(BusPattern(id=number, feed="b", shape="s", route=route, direction=0, headsign="", meters=path.meters,
                                   coords=pack(path.coords), stops="[]"))
        session.commit()
    return session_factory


def test_own_speeds_are_added_up_per_hour_and_survive_a_restart(one_corridor):
    with one_corridor() as session:
        own = OwnSpeeds()
        own(session, [Step(1, 500, 650, 30), Step(2, 500, 1100, 30)], NOW)  # the BM1 is an express bus: not counted
        own(session, [Step(1, 650, 800, 30)], NOW + timedelta(seconds=30))
        OwnSpeeds()(session, [Step(1, 800, 950, 30)], NOW + timedelta(seconds=60))  # restarted
        OwnSpeeds()(session, [Step(1, 950, 1100, 30)], NOW + timedelta(hours=1))
        rows = session.scalars(select(CorridorSpeed).order_by(CorridorSpeed.hour_start)).all()
        assert [(r.corridor, r.hour_start.hour, round(r.meters), r.seconds, r.steps) for r in rows] == [(7, 17, 450, 90, 3), (7, 18, 150, 30, 1)]


def test_old_own_speeds_are_deleted(one_corridor):
    with one_corridor() as session:
        for days in (0, 399, 401):
            session.add(CorridorSpeed(corridor=7, hour_start=NOW - timedelta(days=days), meters=1, seconds=1, steps=1))
        session.commit()
        assert delete_old_corridor_speeds(session, NOW) == 1
        assert len(session.scalars(select(CorridorSpeed)).all()) == 2


# --- new official months


def answer(minutes):
    rows = [f'"{day}","8","B1","N","Brooklyn","Local","a","b","1.0","{minutes}","40"' for day in speeds.DAYS]
    return "\n".join([HEADER, *rows])


def test_a_new_month_is_collected_a_little_at_a_time(session_factory, monkeypatch):
    monkeypatch.setattr(corridors, "official_speeds", lambda: {"newest": "2026-11", "corridors": {"7": {"stretches": [["B1", "a", "b"]]}}})
    asked = []

    def ask(params):
        asked.append(params["$where"])
        if "2027" in params["$where"]:
            return HEADER  # not published yet
        return answer(10 if "2025" in params["$where"] else 8) + "\n" * 100

    with session_factory() as session:
        job, moment, turns = NewMonths(ask), NOW, 0
        while job(session, moment) is None:
            turns, moment = turns + 1, moment + timedelta(minutes=1)
            assert turns < 100
        saved = session.scalars(select(CorridorMonth)).one()
        assert (saved.corridor, saved.month, saved.before, saved.now) == (7, "2026-12", 6.0, 7.5)
        assert len(asked) == 1 + 120
        assert job(session, moment) is None  # January 2027 isn't there yet...
        assert job(session, moment + timedelta(hours=1)) is None
        assert len(asked) == 1 + 120 + 1  # ...and we only look again tomorrow


def test_a_broken_state_website_is_left_alone_for_a_while(session_factory, monkeypatch):
    monkeypatch.setattr(corridors, "official_speeds", lambda: {"newest": "2026-11", "corridors": {}})
    asked = []

    def ask(params):
        asked.append(1)
        raise ConnectionError("down")

    with session_factory() as session:
        job = NewMonths(ask)
        with pytest.raises(ConnectionError):
            job(session, NOW)
        assert job(session, NOW + timedelta(minutes=5)) is None
        assert len(asked) == 1


def test_sampling_keeps_both_ends():
    points = speeds.sample(Path(line((0, 0), (0, 101))), 25)
    assert np.allclose(points[[0, -1]], [[0, 0], [0, 101]], atol=0.5)
