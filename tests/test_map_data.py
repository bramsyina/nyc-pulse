"""Building the map's stations, track segments and routing from a timetable zip."""

import json
import math
import shutil
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from nyc_pulse.db import MapLayer
from nyc_pulse.fetcher import schedule
from nyc_pulse.fetcher.map_data import build_map_data, save_map_layers, simplify
from tests.map_gtfs import BEND, make_map_zip

NOW = datetime(2026, 12, 21, 15, 0, tzinfo=timezone.utc)


@pytest.fixture
def map_data(tmp_path):
    return build_map_data(make_map_zip(tmp_path))


def segments_by_key(data):
    return {(f["properties"]["from"], f["properties"]["to"]): f for f in data["segments"]["features"]}


def meters(a, b):
    return math.hypot((a[0] - b[0]) * 84_000, (a[1] - b[1]) * 110_540)


def test_stations_list_the_lines_that_stop_there(map_data):
    stations = {f["properties"]["id"]: f for f in map_data["stations"]["features"]}
    assert stations["X01"]["properties"] == {"id": "X01", "name": "North Av", "lines": ["A", "C"]}
    assert stations["X02"]["properties"]["lines"] == ["A"]  # the C skips it
    assert stations["X03"]["properties"]["lines"] == ["A", "C", "G"]
    assert stations["X01"]["geometry"] == {"type": "Point", "coordinates": [-73.96, 40.8]}


def test_each_piece_of_track_is_stored_once_pointing_south(map_data):
    segments = segments_by_key(map_data)
    # The northbound A runs over the same track: no reversed copies.
    assert set(segments) == {("X01", "X02"), ("X02", "X03"), ("X01", "X03"), ("X03", "Y09")}
    assert segments[("X01", "X02")]["properties"]["lines"] == ["A"]
    assert segments[("X01", "X03")]["properties"]["lines"] == ["C"]


def test_segments_follow_the_real_track_between_the_stations(map_data):
    coords = segments_by_key(map_data)[("X01", "X02")]["geometry"]["coordinates"]
    assert meters(coords[0], (-73.960, 40.800)) < 2
    assert meters(coords[-1], (-73.965, 40.790)) < 2
    assert list(BEND) in coords  # the bend is kept, not straightened out


def test_a_station_off_its_shape_gets_a_straight_line(map_data):
    coords = segments_by_key(map_data)[("X03", "Y09")]["geometry"]["coordinates"]
    assert coords == [[-73.97, 40.78], [-73.8, 40.7]]


def test_routing_knows_the_order_and_running_times(map_data):
    routing = map_data["routing"]
    assert routing["patterns"]["A..S01R"] == ["X01", "X02", "X03"]
    assert routing["patterns"]["A..N01R"] == ["X03", "X02", "X01"]
    assert routing["previous"]["A:S:X02"] == "X01"
    assert routing["previous"]["A:N:X02"] == "X03"
    # From leaving one station to reaching the next, in seconds.
    assert routing["seconds"]["X01>X02"] == 120
    assert routing["seconds"]["X02>X03"] == 150
    assert routing["seconds"]["X01>X03"] == 240


def test_simplify_drops_points_on_a_straight_line():
    points = [(0, 0), (1, 0.001), (2, 0), (3, 5), (4, 0)]
    assert simplify(points, 1.0) == [0, 2, 3, 4]


def test_map_data_is_saved_as_three_json_layers(session_factory, map_data):
    with session_factory() as session:
        save_map_layers(session, map_data, NOW)
        save_map_layers(session, map_data, NOW)  # replacing works too
        layers = {layer.name: layer for layer in session.scalars(select(MapLayer))}
    assert set(layers) == {"stations", "segments", "routing"}
    assert layers["routing"].feed_version == "map-test"
    assert json.loads(layers["stations"].body)["type"] == "FeatureCollection"


def test_weekly_refresh_also_builds_missing_map_data(session_factory, tmp_path, monkeypatch):
    source = make_map_zip(tmp_path)

    def fake_download(target):  # no network in tests
        shutil.copy(source, target)
        return target

    monkeypatch.setattr(schedule, "download_static_gtfs", fake_download)
    with session_factory() as session:
        assert schedule.refresh_schedule(session, NOW) == "schedule updated (0 rows, map 4 stations)"
        # Everything is fresh now: nothing to do.
        assert schedule.refresh_schedule(session, NOW + timedelta(hours=6)) is None
        # Gaps fresh but the map data gone (an older install): refresh anyway.
        session.query(MapLayer).delete()
        session.commit()
        assert schedule.refresh_schedule(session, NOW + timedelta(hours=12)) is not None
