"""Placing live trains on the map, and the /api/map endpoints."""

import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from nyc_pulse.db import FetchRun, StopArrival, Trip
from nyc_pulse.fetcher.map_data import build_map_data, save_map_layers
from nyc_pulse.web.map_api import colored_segments
from nyc_pulse.web.rate_limit import RateLimiter
from nyc_pulse.web.trains import Call, Routing, place_train
from tests.map_gtfs import make_map_zip

NOW = datetime(2026, 12, 21, 15, 0, tzinfo=timezone.utc)


def at(seconds: int) -> datetime:
    return NOW + timedelta(seconds=seconds)


@pytest.fixture
def map_data(tmp_path):
    return build_map_data(make_map_zip(tmp_path))


@pytest.fixture
def routing(map_data):
    keys = {(f["properties"]["from"], f["properties"]["to"]) for f in map_data["segments"]["features"]}
    return Routing(map_data["routing"], keys)


# --- placing one train ------------------------------------------------------


def test_a_train_runs_from_the_station_it_passed(routing):
    calls = [Call("X01", at(-200), current=False), Call("X02", at(60), True), Call("X03", at(240), True)]
    train = place_train("t1", "080000_A..S01R", "A", "S", calls, routing)
    assert (train.from_station, train.to_station) == ("X01", "X02")
    assert train.arrives == at(60)
    assert train.departs == at(60 - 120)  # the timetable's 2 minutes from X01 to X02


def test_a_train_that_reached_its_last_station_late_also_leaves_late(routing):
    calls = [Call("X01", at(-10), current=False), Call("X02", at(60), True)]
    train = place_train("t1", "080000_A..S01R", "A", "S", calls, routing)
    assert train.departs == at(-10 + 20)  # 20 s at the station, not 2 min before arriving


def test_without_a_passed_station_the_trip_pattern_gives_the_previous_one(routing):
    # The fetcher just started: it never saw this train at X01.
    train = place_train("t1", "080000_A..N01R", "A", "N", [Call("X02", at(30), True)], routing)
    assert (train.from_station, train.to_station) == ("X03", "X02")


def test_an_unknown_pattern_falls_back_to_the_usual_previous_station(routing):
    train = place_train("t1", "080000_A..S", "A", "S", [Call("X02", at(30), True)], routing)
    assert train.from_station == "X01"


def test_a_passed_station_without_track_to_the_next_is_ignored(routing):
    # No track runs from Y09 to X01: the fetcher must have missed stations in between.
    calls = [Call("Y09", at(-400), current=False), Call("X01", at(30), True)]
    train = place_train("t1", "080000_A..N01R", "A", "N", calls, routing)
    assert train.from_station == "X02"


def test_a_train_at_its_first_station_waits_there(routing):
    train = place_train("t1", "080000_A..S01R", "A", "S", [Call("X01", at(30), True)], routing)
    assert train.from_station is None and train.to_station == "X01"
    assert train.departs == train.arrives == at(30)


def test_a_trip_with_no_upcoming_stations_is_left_out(routing):
    assert place_train("t1", "x", "A", "S", [Call("X01", at(-30), False)], routing) is None


# --- shared track ---------------------------------------------------------------


def test_lines_of_different_colors_on_one_track_get_their_own_slot():
    segments = {"features": [{
        "geometry": {"type": "LineString", "coordinates": [[0, 0], [1, 1]]},
        "properties": {"from": "A24", "to": "A25", "lines": ["A", "C", "B", "D"]},
    }]}
    features = colored_segments(segments)["features"]
    assert [(f["properties"]["lines"], f["properties"]["slot"]) for f in features] == [
        (["A", "C"], -0.5), (["B", "D"], 0.5),
    ]
    assert features[0]["properties"]["ids"] == " A C "


# --- the endpoints ------------------------------------------------------------------


@pytest.fixture
def map_app(make_app, session_factory, map_data):
    with session_factory() as session:
        save_map_layers(session, map_data, NOW)
        earlier = FetchRun(feed_id="gtfs-ace", fetched_at=NOW - timedelta(seconds=140), ok=True)
        run = FetchRun(feed_id="gtfs-ace", fetched_at=NOW - timedelta(seconds=20), ok=True)
        session.add_all([earlier, run])
        session.flush()
        seen = {"first_seen_at": NOW, "last_seen_at": NOW}
        session.add(Trip(uid="20261221_080000_A..S01R", feed_id="gtfs-ace", trip_id="080000_A..S01R",
                         route_id="A", line="A", direction="S", start_date="20261221", underway=True,
                         assigned=True, last_seen_run_id=run.id, **seen))
        session.flush()  # the trip row must exist before its stops point to it
        # Older run: the train passed X01 two minutes ago; still to come: X02.
        session.add(StopArrival(trip_uid="20261221_080000_A..S01R", stop_id="X01S", station_id="X01",
                                line="A", direction="S", arrival_time=at(-120), last_seen_run_id=earlier.id, **seen))
        session.add(StopArrival(trip_uid="20261221_080000_A..S01R", stop_id="X02S", station_id="X02",
                                line="A", direction="S", arrival_time=at(45), last_seen_run_id=run.id, **seen))
        session.commit()
    return make_app(NOW)


def test_trains_endpoint_lists_every_running_train(map_app):
    response = map_app.test_client().get("/api/map/trains")
    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "public, max-age=10"
    body = response.json
    assert body["now"] == round(NOW.timestamp())
    assert body["fields"] == ["id", "line", "direction", "from", "to", "departs", "arrives"]
    assert body["trains"] == [
        ["20261221_080000_A..S01R", "A", "S", "X01", "X02", round(at(-75).timestamp()), round(at(45).timestamp())]
    ]


def test_lines_endpoint_has_colored_track_and_our_badges(map_app):
    response = map_app.test_client().get("/api/map/lines")
    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "public, max-age=3600"
    body = response.json
    assert body["type"] == "FeatureCollection"
    assert body["feed_version"] == "map-test"
    piece = next(f for f in body["features"] if f["properties"]["from"] == "X01" and f["properties"]["to"] == "X02")
    assert piece["properties"]["color"] == body["lines"]["A"]["color"]
    assert body["lines"]["GS"]["label"] == "S"


def test_shapes_can_be_rechecked_cheaply_with_their_etag(map_app):
    client = map_app.test_client()
    first = client.get("/api/map/stations")
    assert first.status_code == 200 and first.json["features"]
    again = client.get("/api/map/stations", headers={"If-None-Match": first.headers["ETag"]})
    assert again.status_code == 304 and again.data == b""


def test_map_endpoints_say_so_until_the_map_data_exists(make_app):
    client = make_app(NOW).test_client()
    for path in ("/api/map/lines", "/api/map/stations", "/api/map/trains"):
        response = client.get(path)
        assert response.status_code == 503
        assert "isn't ready yet" in response.json["error"]


def test_map_endpoints_count_toward_the_api_rate_limit(map_app):
    map_app.config["RATE_LIMITERS"]["api"] = RateLimiter(limit=2)
    client = map_app.test_client()
    codes = [client.get("/api/map/trains").status_code for _ in range(3)]
    assert codes == [200, 200, 429]


# --- the map's own style files ---------------------------------------------

STYLES = Path(__file__).resolve().parent.parent / "nyc_pulse" / "web" / "static" / "map" / "styles"


@pytest.mark.parametrize("world, prefix", [("underground", "ug-"), ("street", "st-")])
def test_map_styles_use_only_our_fonts_and_openfreemap(world, prefix):
    style = json.loads((STYLES / f"{world}.json").read_text(encoding="utf-8"))
    assert style["glyphs"] == "/static/map/glyphs/{fontstack}/{range}.pbf"
    assert style["sources"]["openmaptiles"]["url"] == "https://tiles.openfreemap.org/planet"
    assert "sprite" not in style  # no outside icons
    glyph_dir = STYLES.parent / "glyphs"
    for layer in style["layers"]:
        assert layer["id"].startswith(prefix)  # app.js shows one world at a time by prefix
        for font in layer.get("layout", {}).get("text-font", []):
            assert (glyph_dir / font / "0-255.pbf").exists(), font


def test_map_page_credits_its_sources(make_app):
    html = make_app().test_client().get("/").get_data(as_text=True)
    for credit in ["OpenStreetMap", "OpenFreeMap", "MapLibre", "not affiliated"]:
        assert credit in html


def _phone_rule(css: str, selector: str) -> str:
    """The declarations for `selector` inside the phone media query of map.css."""
    phone = css.split("@media (max-width: 640px)", 1)[1]
    match = re.search(re.escape(selector) + r"\s*\{([^}]*)\}", phone)
    assert match, f"{selector} missing from the phone rules"
    return match.group(1)


def test_on_phones_the_credits_button_sits_above_the_world_switch():
    # Real-phone test, week 3: the (i) hid behind the big switch button. Now the
    # credits start above it. Since week 5 the switch shares its row with TONIGHT.
    css = (STYLES.parent / "map.css").read_text(encoding="utf-8")
    switch = _phone_rule(css, ".btn-world")
    credits = _phone_rule(css, ".maplibregl-ctrl-bottom-right")
    rem = lambda rule, name: float(re.search(name + r":\s*(?:calc\()?([\d.]+)rem", rule).group(1))
    switch_top = rem(switch, "bottom") + rem(switch, "min-height")
    assert rem(credits, "bottom") >= switch_top  # same safe-area offset on both
    assert "var(--safe-bottom)" in switch and "var(--safe-bottom)" in credits
    events = _phone_rule(css, ".btn-events")
    assert rem(switch, "right") >= rem(events, "right") + rem(events, "width")  # side by side, never on top
