"""The bike endpoints our map uses: /api/bikes/stations, /status, /stations/<id>."""

from datetime import timedelta

import pytest
from sqlalchemy import insert

from nyc_pulse.db import BikeHourly
from nyc_pulse.fetcher.bikes import fetch_bike_status
from nyc_pulse.timeutil import floor_hour, hour_of_week
from nyc_pulse.web.bikes_api import area_level, compared_to_usual
from tests.test_bikes import NOW, FakeCitiBike


@pytest.fixture
def bike_app(make_app, session_factory):
    with session_factory() as session:
        fetch_bike_status(session, NOW, download=FakeCitiBike())
    return make_app(NOW + timedelta(seconds=40))


def test_stations_list_every_station_once_in_a_fixed_order(bike_app):
    response = bike_app.test_client().get("/api/bikes/stations")
    assert response.status_code == 200
    body = response.get_json()
    assert body["fields"] == ["id", "name", "lon", "lat", "capacity", "region"]
    assert [s[0] for s in body["stations"]] == [f"st-{n}" for n in range(1, 8)]
    assert response.headers["Cache-Control"] == "public, max-age=3600"
    assert response.headers["X-Robots-Tag"] == "noindex"


def test_status_lines_up_with_the_station_list(bike_app):
    client = bike_app.test_client()
    stations = client.get("/api/bikes/stations").get_json()
    status = client.get("/api/bikes/status").get_json()
    assert status["version"] == stations["version"]
    by_id = dict(zip([s[0] for s in stations["stations"]], status["stations"]))
    assert by_id["st-1"] == [12, 4, 17, "ok"]
    assert by_id["st-2"][3] == "empty"
    assert by_id["st-3"][3] == "full"
    assert by_id["st-5"][3] == "closed"  # not renting: out of service, not empty
    assert by_id["st-7"][3] == "closed"


def test_closed_stations_never_make_an_area_look_dry(bike_app):
    client = bike_app.test_client()
    outlines = client.get("/api/bikes/stations").get_json()["areas"]
    status = client.get("/api/bikes/status").get_json()
    areas = [dict(zip(status["area_fields"], row)) for row in status["areas"]]
    # st-4 (2 bikes) shares its hexagon with closed st-5 (0 bikes). Only st-4 counts.
    brooklyn = [a for a in areas if a["bikes"] == 2]
    assert len(brooklyn) == 1 and brooklyn[0]["stations"] == 1
    assert brooklyn[0]["level"] == "low"
    assert sum(a["stations"] for a in areas) == 5  # st-5 and st-7 left out
    # A hexagon with only a closed station (st-7) doesn't appear at all.
    assert all(a["stations"] > 0 for a in areas)
    assert all(a["area"] in outlines for a in areas)
    assert len(outlines[areas[0]["area"]]) == 7  # a closed hexagon ring


@pytest.mark.parametrize(("stations", "bikes", "empty", "level"), [
    (4, 20, 0, "good"), (4, 8, 1, "low"), (4, 3, 1, "dry"), (2, 30, 1, "dry"),
])
def test_area_levels(stations, bikes, empty, level):
    assert area_level(stations, bikes, empty) == level


@pytest.mark.parametrize(("empty", "full", "level"), [(0, 2, "full"), (0, 1, "good"), (2, 2, "dry")])
def test_an_area_is_full_when_half_its_stations_have_no_free_dock(empty, full, level):
    assert area_level(4, 60, empty, full) == level


def test_status_says_how_old_the_data_is_and_when_it_is_not_live(make_app, session_factory):
    with session_factory() as session:
        fetch_bike_status(session, NOW, download=FakeCitiBike())
    fresh = make_app(NOW + timedelta(minutes=3)).test_client().get("/api/bikes/status").get_json()
    assert fresh["stale"] is False and 180 <= fresh["age_seconds"] <= 190
    old = make_app(NOW + timedelta(minutes=16)).test_client().get("/api/bikes/status").get_json()
    assert old["stale"] is True


def test_one_station_for_its_panel(bike_app):
    body = bike_app.test_client().get("/api/bikes/stations/st-1").get_json()
    assert (body["bikes"], body["ebikes"], body["classic"], body["docks"]) == (12, 4, 8, 17)
    assert body["state"] == "ok" and body["region"] == "New York"
    assert body["usual_bikes"] is None  # no earlier weeks yet


def test_a_station_compares_with_the_same_hour_in_earlier_weeks(make_app, session_factory):
    with session_factory() as session:
        fetch_bike_status(session, NOW, download=FakeCitiBike())
        hour = floor_hour(NOW)
        rows = [{"station_id": "st-1", "hour_start": hour - timedelta(weeks=w), "hour_of_week": hour_of_week(hour),
                 "samples": 60, "bikes_sum": 60 * 26, "min_bikes": 20, "empty_samples": 0, "full_samples": 0}
                for w in (1, 2, 3)]
        session.execute(insert(BikeHourly), rows)
        session.commit()
    body = make_app(NOW).test_client().get("/api/bikes/stations/st-1").get_json()
    assert body["usual_bikes"] == 26.0
    assert body["compared_to_usual"] == "emptier than usual"  # 12 now vs 26 usual


@pytest.mark.parametrize(("bikes", "usual", "text"), [
    (12, 26.0, "emptier than usual"), (24, 26.0, "about usual"), (12, 7.0, "fuller than usual"),
    (1, 3.0, "about usual"),  # half, but only 2 fewer: not worth saying
    (5, None, None),
])
def test_compared_to_usual(bikes, usual, text):
    assert compared_to_usual(bikes, usual) == text


def test_unknown_or_odd_station_ids_are_not_found(bike_app):
    client = bike_app.test_client()
    assert client.get("/api/bikes/stations/st-99").status_code == 404
    assert client.get("/api/bikes/stations/%3Cscript%3E").status_code == 404


def test_there_is_no_history_or_bulk_export(bike_app):
    # Citi Bike's policy: no re-hosting the data as a dataset. Only "now" goes out.
    client = bike_app.test_client()
    for path in ("/api/bikes/history", "/api/bikes/snapshots", "/api/bikes/hourly", "/api/bikes/export",
                 "/api/bikes/stations/st-1/history"):
        assert client.get(path).status_code == 404, path
    routes = {rule.rule for rule in bike_app.url_map.iter_rules() if rule.rule.startswith("/api/bikes")}
    assert routes == {"/api/bikes/stations", "/api/bikes/status", "/api/bikes/stations/<station_id>"}


def test_bike_endpoints_say_so_until_the_data_exists(make_app):
    client = make_app().test_client()
    assert client.get("/api/bikes/stations").status_code == 503
    assert client.get("/api/bikes/status").status_code == 503
