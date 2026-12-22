"""The connection rules (static/map/connections.js), run in V8: what one layer says about another."""

import json
import os
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from nyc_pulse.web.events_api import is_big

if os.environ.get("CI"):
    import py_mini_racer  # in CI these tests must run, never skip
else:
    py_mini_racer = pytest.importorskip("py_mini_racer", reason="pip install -r requirements-dev.txt")

MAP = Path(__file__).resolve().parents[1] / "nyc_pulse" / "web" / "static" / "map"
NOW = 1798005600  # Wednesday 23 December 2026, 1 AM in New York
MINUTE = 60
HERE = [-73.99, 40.73]
KM_NORTH = 1 / 110.54  # degrees of latitude


@pytest.fixture(scope="module")
def js():
    source = "".join((MAP / name).read_text(encoding="utf-8") for name in ("fields.js", "whatson.js", "connections.js"))
    source = re.sub(r"^import .*$", "", source, flags=re.M).replace("export ", "")
    with py_mini_racer.MiniRacer() as ctx:
        # The test engine has no New York clock: this stand-in is for winter only (UTC-5).
        ctx.eval("""var Intl = { DateTimeFormat: function () { return { format: (d) => {
            const h = (d.getUTCHours() + 19) % 24, m = String(d.getUTCMinutes()).padStart(2, "0");
            return `${h % 12 || 12}:${m} ${h < 12 ? "AM" : "PM"}`; } }; } };""")
        ctx.eval(source)
        yield lambda name, *args: json.loads(ctx.eval(f"JSON.stringify({name}(...{json.dumps(args)}))"))


def line(running=5, worse=False, waiting=False, has_data=True):
    return {"has_data": has_data, "trains_running": running, "worse_than_usual": worse, "no_trains_too_long": waiting}


def stop(name, lines, km_north=0.0):
    return {"properties": {"id": name, "name": name, "lines": lines}, "geometry": {"coordinates": [HERE[0], HERE[1] + km_north * KM_NORTH]}}


def bike_station(name, bikes, km_north):
    return {"name": name, "bikes": bikes, "docks": 5, "lon": HERE[0], "lat": HERE[1] + km_north * KM_NORTH}


# --- when is something wrong ---------------------------------------------------------------


@pytest.mark.parametrize(("statuses", "expected"), [
    ({"A": line(), "C": line()}, []),
    ({"A": line(worse=True), "C": line()}, ["A"]),
    ({"A": line(), "C": line(waiting=True)}, ["C"]),
    ({"A": line(), "C": line(running=0)}, []),  # the C is simply off at night: the A still runs here
    ({"A": line(running=0), "C": line(running=0)}, ["A", "C"]),  # nothing runs here now
    ({"A": line(running=0, has_data=False), "C": line(running=0)}, []),  # the feed is down: we don't know
    ({"A": line(worse=None), "C": line()}, []),  # too little data to compare
    ({}, []),
])
def test_which_lines_have_a_problem(js, statuses, expected):
    assert js("troubledLines", ["A", "C"], statuses) == expected


def test_a_station_without_lines_has_no_problem(js):
    assert js("troubledLines", [], {}) == []


# --- bikes ---------------------------------------------------------------------------------


def test_only_stations_that_have_a_bike_closest_first(js):
    stations = [bike_station("far", 9, 1.5), bike_station("third", 1, 0.9), bike_station("empty", 0, 0.1), bike_station("first", 2, 0.2),
                bike_station("fourth", 8, 1.1), bike_station("second", 4, 0.4)]
    assert [found["item"]["name"] for found in js("bikesNear", HERE, stations)] == ["first", "second", "third"]


def test_no_bikes_close_by_is_an_empty_list(js):
    assert js("bikesNear", HERE, [bike_station("far", 9, 1.3), bike_station("empty", 0, 0.1)]) == []


def test_a_lines_closest_stop_is_one_of_that_line(js):
    stops = [stop("other line", ["7"], 0.1), stop("ours", ["G"], 0.8), stop("ours, further", ["G", "F"], 3)]
    assert js("closestStop", HERE, stops, ["G"])["properties"]["name"] == "ours"
    assert js("closestStop", HERE, stops, []) is None


# --- heavy weather -------------------------------------------------------------------------


@pytest.mark.parametrize(("rate", "kind", "text"), [
    (7.5, "rain", None),  # moderate
    (7.6, "rain", "Heavy rain"),
    (55, "rain", "Violent rain"),
    (4.9, "snow", None),  # snow counts as melted water, so it's heavy sooner
    (5, "snow", "Heavy snow"),
    (12, "storm", "Heavy storms"),
])
def test_only_heavy_weather_is_worth_a_mention(js, rate, kind, text):
    found = js("heavyWeatherAt", [stop("Astor Pl", ["6"])], [[*HERE, rate, kind]])
    assert (found and found["text"]) == text


def test_the_heaviest_weather_along_the_line_names_its_station(js):
    stops = [stop("dry", ["G"]), stop("wet", ["G"], 5), stop("wetter", ["G"], 10)]
    cells = [[HERE[0], HERE[1] + 5 * KM_NORTH, 9, "rain"], [HERE[0], HERE[1] + 10.5 * KM_NORTH, 20, "rain"], [HERE[0], HERE[1] + 30 * KM_NORTH, 49, "rain"]]
    assert js("heavyWeatherAt", stops, cells)["stop"]["properties"]["name"] == "wetter"
    assert js("heavyWeatherAt", stops, cells[2:]) is None  # heavy, but nowhere near this line
    assert js("heavyWeatherAt", stops, []) is None


# --- a big event that ends soon --------------------------------------------------------------


def event(**more):
    values = {"title": "Lantern Festival", "big": True, "end": NOW + 60 * MINUTE, "lat": HERE[1], "lon": HERE[0], **more}
    return {key: value for key, value in values.items() if value is not None}


@pytest.mark.parametrize(("details", "shown"), [
    ({}, True),
    ({"end": NOW + 90 * MINUTE}, True),
    ({"end": NOW + 91 * MINUTE}, False),  # not soon
    ({"end": NOW}, False),  # over
    ({"end": None}, False),  # the end isn't known
    ({"permit_hours": True}, False),  # a permit's end includes packing up: not really known
    ({"big": None}, False),
    ({"lat": None, "lon": None}, False),  # no place, so not "nearby"
    ({"lat": HERE[1] + 0.7 * KM_NORTH}, True),
    ({"lat": HERE[1] + 0.9 * KM_NORTH}, False),
])
def test_when_the_event_note_shows(js, details, shown):
    assert (js("bigEventEnding", HERE, [event(**details)], NOW) is not None) == shown


def test_the_soonest_one_wins_and_reads_well(js):
    found = js("bigEventEnding", HERE, [event(title="later", end=NOW + 80 * MINUTE), event(title="first", end=NOW + 30 * MINUTE)], NOW)
    assert found["title"] == "first"
    assert js("endingText", found) == "Event ends around 1:30 AM nearby"


@pytest.mark.parametrize(("title", "place", "quiet", "big"), [
    ("Winter Lantern Festival", "Snug Harbor", False, True),
    ("Christmas Caroling", "Garibaldi Plaza", False, True),
    ("New Year’s Eve Celebration in Prospect Park", "Grand Army Plaza", False, True),
    ("Jingle Jangle 5k", "Prospect Park", False, True),
    ("Bell Tower Tree Lighting", "Van Cortlandt Park", True, False),  # up for weeks
    ("Kids Week: Kids Science Fair", "Crotona Park", False, False),
    ("Holiday Concert", "Al Oerter Recreation Center", False, False),
    ("Birding: Owls", "Pelham Bay Park", False, False),
    ("Nyerere Lecture", "City Hall Park", False, False),
])
def test_what_counts_as_big_goes_by_the_kind_of_event(title, place, quiet, big):
    assert is_big(SimpleNamespace(title=title, place=place, quiet=quiet)) is big
