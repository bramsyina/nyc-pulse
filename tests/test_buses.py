"""Live buses: reading the feeds, matching a bus to its path, calm back-off, and the key
that may never show up anywhere."""

import json
import logging
from datetime import datetime, timedelta, timezone

import pytest
import requests
from sqlalchemy import func, select

from nyc_pulse.buses.cells import cell
from nyc_pulse.buses.feed import BusFix, parse_positions, parse_times
from nyc_pulse.buses.names import is_express, route_key, route_label
from nyc_pulse.buses.paths import Path, pack, pack_stops, unpack, unpack_stops
from nyc_pulse.buses.timetable import FILES, read_timetable
from nyc_pulse.buses.tracking import draw_limit, follow
from nyc_pulse.db import BusPattern, BusStop, BusTrip, SourceData
from nyc_pulse.fetcher import buses
from nyc_pulse.fetcher.buses import Backoff, BusWorker, FeedError, refresh_timetable
from nyc_pulse.fetcher.polite import source
from nyc_pulse.redact import RedactingFormatter
from tests.bus_gtfs import LAT, lon, make_bus_zip
from tests.conftest import FIXTURES

KEY = "test-key/with+odd=letters-1234"
FEED = 1_798_056_000  # any moment


@pytest.fixture(scope="module")
def timetable(tmp_path_factory):
    patterns, stops = read_timetable(make_bus_zip(tmp_path_factory.mktemp("gtfs") / "b.zip"))
    return {p.shape: p for p in patterns}, stops


def path_of(pattern):
    return Path(pattern.coords, pattern.stops, pattern.meters)


def fix(meters, at, trip="e1", lat=LAT, next_stop="", bus="7001", route="B1"):
    return BusFix(bus, trip, route, lon(meters), lat, 90, at, next_stop, "")


# --- names and feeds -------------------------------------------------------------------


def test_one_spelling_per_route():
    assert [route_key(r) for r in ("Q06", "M15+", "BX12", "bxm1", "Q100")] == ["Q6", "M15+", "BX12", "BXM1", "Q100"]
    assert [route_label(r) for r in ("BX12+", "BXM1", "B41")] == ["Bx12 SBS", "BxM1", "B41"]
    assert [is_express(r) for r in ("BXM1", "SIM1C", "X27", "QM5", "BM1", "B1", "BX1", "Q44+", "M15+")] == [True] * 5 + [False] * 4


def test_the_real_feeds_are_read():
    made, fixes = parse_positions((FIXTURES / "bus-positions.pb").read_bytes())
    assert len(fixes) > 20 and {f.route for f in fixes} == {"B35", "M15+"}
    assert all(f.bus.isalnum() and f.trip and f.next_stop and 0 <= made - f.at < 3600 for f in fixes)
    made, rows = parse_times((FIXTURES / "bus-times.pb").read_bytes(), now=made)
    assert len(rows) > 20
    assert all(made - 120 <= when <= made + 46 * 60 for _, _, _, times in rows for _, when in times)


def test_a_position_outside_the_city_is_dropped():
    from nyct_gtfs.compiled_gtfs import gtfs_realtime_pb2

    message = gtfs_realtime_pb2.FeedMessage()
    message.header.gtfs_realtime_version = "1.0"
    for number, (x, y) in {"1": (0.0, 0.0), "2": (-73.95, 40.65), "3": (-73.95, 40.65)}.items():
        entity = message.entity.add(id=number)
        entity.vehicle.vehicle.id = f"MTA NYCT_{number}"
        entity.vehicle.position.longitude, entity.vehicle.position.latitude = x, y
        entity.vehicle.trip.route_id = "" if number == "3" else "B1"  # no route: nothing we can show
        entity.vehicle.timestamp = FEED
    assert [f.bus for f in parse_positions(message.SerializeToString())[1]] == ["2"]


# --- paths and matching -----------------------------------------------------------------


def test_stops_get_their_place_along_the_path(timetable):
    patterns, _ = timetable
    assert patterns["east"].stops == [("100", 0.0), ("101", pytest.approx(500, abs=2)), ("102", pytest.approx(1000, abs=2)), ("103", pytest.approx(1500, abs=2))]
    assert len(patterns["east"].coords) == 2  # 31 points on a straight street are really 2
    assert sorted(patterns["east"].trips) == ["e1", "e2"]
    # The loop comes back to stop 102: the second visit is further along, not the first one again.
    assert [round(m, -2) for _, m in patterns["loop"].stops] == [0, 500, 1000, 1500, 2400]


def test_a_path_survives_packing(timetable):
    coords = timetable[0]["loop"].coords
    assert unpack(pack(coords)) == [pytest.approx(point, abs=1e-5) for point in coords]


def test_a_corner_passed_twice_is_told_apart(timetable):
    loop = path_of(timetable[0]["loop"])
    corner = (lon(1000), LAT)
    assert loop.locate(*corner, last=900) == pytest.approx(1000, abs=5)
    assert loop.locate(*corner, last=2300) == pytest.approx(2444, abs=5)
    assert loop.locate(*corner, next_stop="103") == pytest.approx(1000, abs=5)  # first sight: before its next stop
    assert loop.locate(lon(500), LAT + 0.01) is None  # a kilometer away from the street


def test_direction_comes_from_the_trip(timetable):
    """The same spot, two directions: each bus gets its own path and its own meters."""
    patterns, _ = timetable
    east, west = path_of(patterns["east"]), path_of(patterns["west"])
    assert east.locate(lon(400), LAT) == pytest.approx(400, abs=5)
    assert west.locate(lon(400), LAT) == pytest.approx(1100, abs=5)
    assert west.piece(1100, 1200)[0][0] > west.piece(1100, 1200)[-1][0]  # heading west


# --- from one position to the next --------------------------------------------------------


def drive(path, positions):
    tracked, steps = None, []
    for one in positions:
        tracked, step = follow(tracked, one, 1, path)
        steps.append(step)
    return tracked, steps


def test_speed_is_what_the_bus_drove(timetable):
    path = path_of(timetable[0]["east"])
    tracked, steps = drive(path, [fix(100, 0), fix(250, 30), fix(400, 60)])
    assert steps[0] is None and [round(s.end - s.start) for s in steps[1:]] == [150, 150]
    assert tracked.speed == pytest.approx(5, abs=0.1)


def test_gps_noise_of_a_standing_bus_adds_up_to_nothing(timetable):
    path = path_of(timetable[0]["east"])
    wobble = [500, 508, 493, 505, 498, 500]
    tracked, steps = drive(path, [fix(m, i * 30) for i, m in enumerate(wobble)])
    assert abs(sum(s.end - s.start for s in steps[1:])) < 2 and sum(s.seconds for s in steps[1:]) == 150
    assert tracked.speed < 0.2


def test_jumps_silence_and_new_trips_are_not_speed(timetable):
    path = path_of(timetable[0]["east"])
    assert drive(path, [fix(0, 0), fix(1400, 10)])[1][1] is None  # 1.4 km in 10 seconds
    assert drive(path, [fix(0, 0), fix(300, 400)])[1][1] is None  # silent for too long
    assert drive(path, [fix(1400, 0), fix(100, 30)])[1][1] is None  # far back
    assert drive(path, [fix(100, 0), fix(200, 30, trip="e2")])[1][1] is None  # another trip


def test_a_bus_is_never_drawn_past_its_next_stop(timetable):
    path = path_of(timetable[0]["east"])
    fast, _ = drive(path, [fix(100, 0), fix(450, 30, next_stop="101")])
    assert draw_limit(fast, path) == pytest.approx(500, abs=2)
    slow, _ = drive(path, [fix(20, 0), fix(20, 30, next_stop="101")])
    assert draw_limit(slow, path) == pytest.approx(80, abs=2)  # standing still: at most a little
    last, _ = drive(path, [fix(1499, 0, next_stop="103")])
    assert draw_limit(last, path) <= path.meters


# --- the timetable job ---------------------------------------------------------------------


def load_timetable(session, now, versions=None, closed=()):
    made = []

    def download(name, target):
        made.append(name)
        make_bus_zip(target, closed) if name == "b" else make_empty_zip(target)

    note = refresh_timetable(session, now, versions=lambda: versions or {"b": "one"}, download=download)
    return note, made


def make_empty_zip(target):
    import zipfile

    with zipfile.ZipFile(target, "w") as archive:
        archive.writestr("stops.txt", "stop_id,stop_name,stop_lat,stop_lon\n")
        archive.writestr("trips.txt", "route_id,trip_id,service_id,trip_headsign,direction_id,shape_id\n")
        archive.writestr("stop_times.txt", "trip_id,arrival_time,departure_time,stop_id,stop_sequence\n")
        archive.writestr("shapes.txt", "shape_id,shape_pt_lat,shape_pt_lon,shape_pt_sequence\n")


NOW = datetime(2026, 12, 23, 18, 0, tzinfo=timezone.utc)


def test_the_timetable_is_only_downloaded_when_it_changed(session_factory):
    with session_factory() as session:
        assert load_timetable(session, NOW) == ("bus timetable: 4 stops", FILES)
        first_ids = set(session.scalars(select(BusPattern.id)))
        assert session.scalar(select(func.count()).select_from(BusTrip)) == 5
        assert json.loads(session.get(BusStop, "100").routes) == ["B1", "B2+", "X9"]  # express last
        assert load_timetable(session, NOW + timedelta(days=1)) == (None, [])  # not even asked
        assert load_timetable(session, NOW + timedelta(days=8)) == (None, [])  # asked, same version
        note, made = load_timetable(session, NOW + timedelta(days=16), {"b": "two"})
        assert note and made == FILES
        assert first_ids.isdisjoint(session.scalars(select(BusPattern.id)))  # an old id never points at a new path
        assert session.scalar(select(func.count()).select_from(BusTrip)) == 5


def test_a_changed_reader_reads_the_timetable_again_right_away(session_factory, monkeypatch):
    with session_factory() as session:
        load_timetable(session, NOW)
        monkeypatch.setattr(buses, "READING", buses.READING + 1)
        assert load_timetable(session, NOW + timedelta(hours=1))[1] == FILES
        assert load_timetable(session, NOW + timedelta(hours=2)) == (None, [])


def test_a_timing_point_is_kept_for_the_speeds_but_visitors_never_see_it(session_factory, make_app, tmp_path):
    """Nobody can get on or off at 102, and at 101 only from the B2."""
    closed = {("e1", 101), ("w1", 101)} | {(trip, 102) for trip in ("e1", "e2", "w1", "l1")}
    patterns, _ = read_timetable(make_bus_zip(tmp_path / "b.zip", closed))
    east = next(p for p in patterns if p.shape == "east")
    assert [stop for stop, _ in east.stops] == ["100", "101", "102", "103"] and east.timing_points == {"101", "102"}
    text = pack_stops(east.stops, east.timing_points)
    assert unpack_stops(text) == east.stops and [stop for stop, _ in unpack_stops(text, public_only=True)] == ["100", "103"]
    assert unpack_stops('[["100",0.0]]', public_only=True) == [("100", 0.0)]  # rows saved before this existed
    with session_factory() as session:
        assert load_timetable(session, NOW, closed=closed)[0] == "bus timetable: 3 stops"
        assert json.loads(session.get(BusStop, "101").routes) == ["B2+"]
        worker = BusWorker(session_factory, KEY, ask=lambda name, key: b"", refresh_timetable=lambda s, n: None)
        fixes = [fix(400, int(NOW.timestamp()) - 20, next_stop="101")]
        worker.fleet.load(session, fixes)
        worker.fleet.update(fixes, int(NOW.timestamp()))
        live = source(session, buses.LIVE)
        live.fetched_at, live.data_time, live.body = NOW, NOW, json.dumps({"buses": worker.fleet.rows()})
        session.commit()
    client = make_app(NOW).test_client()
    assert [s["name"] for s in client.get("/api/map/bus/7001").json["stops"]] == ["STOP 3"]
    assert [b["stops_away"] for b in client.get("/api/map/bus-stops/next?ids=103").json["stops"][0]["next"]] == [0]


# --- the worker: pace, back-off, and the key --------------------------------------------------


class FakeMta:
    def __init__(self):
        self.asked, self.problem = [], None

    def __call__(self, name, key):
        self.asked.append(name)
        if self.problem:
            raise self.problem
        return (FIXTURES / ("bus-positions.pb" if name == "vehiclePositions" else "bus-times.pb")).read_bytes()


@pytest.fixture
def worker(session_factory):
    mta = FakeMta()
    worker = BusWorker(session_factory, KEY, ask=mta, refresh_timetable=lambda session, now: None)
    worker.mta = mta
    return worker


def run(worker, start, seconds):
    for passed in range(0, seconds + 1, buses.TICK_SECONDS):
        worker.tick(start + timedelta(seconds=passed))


def use_map(session_factory, at):
    with session_factory() as session:
        source(session, buses.MAP_USED).data_time = at
        session.commit()


def test_positions_every_30_seconds_and_times_only_when_the_map_is_used(worker, session_factory):
    run(worker, NOW, 119)
    assert worker.mta.asked == ["vehiclePositions"] * 4  # nobody is looking: no arrival times at all
    use_map(session_factory, NOW + timedelta(seconds=120))
    worker.mta.asked.clear()
    run(worker, NOW + timedelta(seconds=120), 115)
    assert worker.mta.asked.count("vehiclePositions") == 4 and worker.mta.asked.count("tripUpdates") == 2
    worker.mta.asked.clear()
    run(worker, NOW + timedelta(minutes=13), 60)  # more than 10 minutes after the last visitor
    assert "tripUpdates" not in worker.mta.asked


def test_it_backs_off_calmly_and_the_old_data_stays(worker, session_factory):
    run(worker, NOW, 0)
    worker.mta.problem = FeedError("answered 429", 429, retry_after=200)
    worker.mta.asked.clear()
    run(worker, NOW + timedelta(seconds=30), 195)
    assert len(worker.mta.asked) == 1  # asked once, then waited the 200 seconds it was told
    run(worker, NOW + timedelta(seconds=230), 100)
    assert len(worker.mta.asked) == 2
    with session_factory() as session:
        assert session.get(SourceData, buses.LIVE).fetched_at == NOW  # so the map can see that it's old
    worker.mta.problem = None
    run(worker, NOW + timedelta(minutes=10), 0)
    assert worker.backoff.failures == 0


def test_a_refused_key_is_left_alone_for_long():
    backoff, waits = Backoff(), []
    for _ in range(5):
        waits.append(backoff.failed(FeedError("answered 403", 403), NOW))
    assert waits == [600, 1200, 2400, 3600, 3600]
    assert [Backoff(failures=n).failed(FeedError("Timeout"), NOW) for n in range(6)] == [30, 60, 120, 240, 480, 600]


def test_the_key_never_shows_up(worker, session_factory, monkeypatch, capsys):
    """The key is part of the address, and requests puts addresses in its errors."""
    monkeypatch.setenv("MTA_BUS_API_KEY", KEY)
    from urllib.parse import quote

    seen = []

    def refuse(url, params=None, **options):
        seen.append(params["key"])
        raise requests.ConnectionError(f"HTTPSConnectionPool: Max retries exceeded with url: {url}?key={quote(params['key'], safe='')}")

    monkeypatch.setattr(buses.requests, "get", refuse)
    with pytest.raises(FeedError) as caught:
        buses.ask("vehiclePositions", KEY)
    assert seen == [KEY] and caught.value.__cause__ is None and caught.value.__suppress_context__
    assert str(caught.value) == "ConnectionError"

    class Refused:
        status_code, content, headers = 403, b"", {"Retry-After": "soon"}
        url = f"https://example.com/?key={KEY}"

    monkeypatch.setattr(buses.requests, "get", lambda *a, **k: Refused())
    logger, lines = logging.getLogger("nyc_pulse.fetcher.buses"), []

    class Collect(logging.Handler):
        def emit(self, record):
            lines.append(self.format(record))

    handler = Collect()
    handler.setFormatter(RedactingFormatter("%(message)s"))
    logger.addHandler(handler)
    try:
        worker.ask = buses.ask
        worker.tick(NOW)
        logger.error("a library said: %s", f"GET /vehiclePositions?key={quote(KEY, safe='')} and {KEY}")
    finally:
        logger.removeHandler(handler)
    text = " ".join([*lines, worker.note, capsys.readouterr().out])
    assert "answered 403" in text and "[hidden]" in text
    assert KEY not in text and quote(KEY, safe="") not in text
    with session_factory() as session:
        assert all(KEY not in (row.body or "") for row in session.scalars(select(SourceData)))


def test_no_key_means_no_buses(session_factory, monkeypatch):
    monkeypatch.setenv("MTA_BUS_API_KEY", "")
    assert buses.start_bus_worker(session_factory)[0] is None


# --- the API ------------------------------------------------------------------------------------


@pytest.fixture
def city(session_factory, make_app):
    """Three buses on the made-up street, and the website looking at them."""
    with session_factory() as session:
        load_timetable(session, NOW)
    second = int(NOW.timestamp())
    fixes = [fix(400, second - 20, next_stop="101"), fix(1400, second - 20, trip="w1", next_stop="102", bus="7002"),
             fix(200, second - 290, trip="e2", next_stop="102", bus="7003"), fix(300, second - 20, trip="unknown", bus="7004")]
    worker = BusWorker(session_factory, KEY, ask=lambda name, key: b"", refresh_timetable=lambda s, n: None)
    with session_factory() as session:
        worker.fleet.load(session, fixes)
        worker.fleet.update(fixes, second)
        live = source(session, buses.LIVE)
        live.fetched_at, live.data_time, live.body = NOW, NOW - timedelta(seconds=10), json.dumps({"buses": worker.fleet.rows()})
        session.commit()
    return lambda seconds=0: make_app(NOW + timedelta(seconds=seconds)).test_client()


SQUARE = "/api/map/buses/{}/{}".format(*cell(lon(700), LAT, 13))


def rows(answer):
    return {row[0]: dict(zip(answer.json["fields"], row)) for row in answer.json["buses"]}


def test_buses_come_with_the_road_ahead(city):
    answer = city().get(SQUARE)
    found = rows(answer)
    assert answer.json["age_seconds"] == 10 and not answer.json["not_live"] and answer.cache_control.max_age == 10
    assert found["7001"]["meters"] == pytest.approx(400, abs=2) and found["7001"]["limit"] <= 502
    east, west = found["7001"]["path"], found["7002"]["path"]
    assert sum(east[2::2]) > 0 > sum(west[2::2])  # one drives east, the other west
    assert "path" not in found["7004"]  # a trip the timetable doesn't know: just a dot where it is
    assert "7003" not in rows(city(20).get(SQUARE))  # silent for more than five minutes: gone


def test_old_data_says_so(city):
    assert city(50).get(SQUARE).json["age_seconds"] == 60
    assert city(240).get(SQUARE).json["not_live"] is True


def test_a_bus_shows_its_next_stop_first_and_the_times_later(city, session_factory):
    body = city().get("/api/map/bus/7001").json
    assert (body["route"], body["destination"], body["position_age"], body["times_ready"]) == ("B1", "EAST END", 20, False)
    assert [(s["name"], s["time"]) for s in body["stops"]] == [("STOP 1", None), ("STOP 2", None), ("STOP 3", None)]
    second = int(NOW.timestamp())
    with session_factory() as session:
        state = source(session, buses.TIMES)
        state.fetched_at = state.data_time = NOW
        state.body = json.dumps([["7001", buses.trip_mark("e1"), "B1", 0, [["101", second + 60], ["102", second + 200]]]])
        session.commit()
    body = city().get("/api/map/bus/7001").json
    assert body["times_ready"] and [s["time"] for s in body["stops"]] == [second + 60, second + 200, None]
    assert city(300).get("/api/map/bus/7001").status_code == 404


def test_next_buses_at_a_stop(city):
    body = city().get("/api/map/bus-stops/next?ids=102,nope").json
    assert [s["name"] for s in body["stops"]] == ["STOP 2"] and body["times_ready"] is False
    assert [(b["bus"], b["stops_away"]) for b in body["stops"][0]["next"]] == [("7002", 0), ("7001", 1), ("7003", 0)]
    client = city()
    assert client.get("/api/map/bus-stops/next?ids=").status_code == 400
    assert client.get("/api/map/bus-stops/next?ids=1,2,3,4,5,6").status_code == 400
    assert client.get("/api/map/bus-stops/next?ids=1%27--").status_code == 400


def test_stops_in_a_square(city):
    answer = city().get("/api/map/bus-stops/{}/{}".format(*cell(lon(0), LAT, 14)))
    assert answer.json["stops"][0][:2] == ["100", "STOP 0"] and answer.json["stops"][0][4] == ["B1", "B2 SBS", "X9"]
    assert city().get("/api/map/bus-stops/1/1").json["stops"] == []


def test_using_the_map_leaves_only_a_time(city, session_factory):
    city().get("/api/map/trains")
    with session_factory() as session:
        note = session.get(SourceData, buses.MAP_USED)
        assert note.data_time == NOW and note.body is None


def test_without_buses_the_map_says_not_yet(make_app):
    client = make_app(NOW).test_client()
    assert client.get(SQUARE).status_code == 503
    assert client.get("/api/map/bus/1").status_code == 404
