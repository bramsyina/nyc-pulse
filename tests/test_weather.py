"""Weather: the radar reader, rain and snow cells, the NWS forecast, and /api/weather/now.

The radar files are built here in the test (a small grid around New York in
the same GRIB2 + PNG format NOAA's MRMS uses), so no NOAA file is stored in
the repo. The forecast fixtures are real, trimmed NWS answers (public domain).
"""

import gzip
import io
import json
import struct
from datetime import datetime, timedelta, timezone

import pytest
from PIL import Image

from nyc_pulse.db import SourceData
from nyc_pulse.fetcher.grib import GribError, _signed, read_grid
from nyc_pulse.fetcher.polite import Download
from nyc_pulse.fetcher.weather import (
    AREAS,
    condition,
    fetch_forecasts,
    fetch_radar,
    intensity,
    parse_hourly_forecast,
    precipitation_kind,
    wet_cells,
)
from tests.conftest import FIXTURES

RADAR_TIME = datetime(2026, 12, 21, 17, 44, tzinfo=timezone.utc)
FORECAST_NOW = datetime(2026, 12, 21, 17, 30, tzinfo=timezone.utc)

# Our test grid: 0.01 degree cells, from 41.00 N / 74.40 W, 90 x 60 cells.
NORTH, WEST, STEP, COLUMNS, ROWS = 41.0, -74.4, 0.01, 90, 60


def cell(lat: float, lon: float) -> tuple[int, int]:
    return round((NORTH - lat) / STEP), round((lon - WEST) / STEP)


def grib2(values: dict, *, background: int, bits: int, reference: float, decimal: int, time=RADAR_TIME) -> bytes:
    """A gzipped GRIB2 file like MRMS's: one lat/lon grid, numbers packed as a PNG.
    `values` maps (row, col) to the raw pixel value; everything else is `background`."""
    image = Image.new("I;16" if bits == 16 else "L", (COLUMNS, ROWS), background)
    for (row, col), raw in values.items():
        image.putpixel((col, row), raw)
    png = io.BytesIO()
    image.save(png, format="PNG")

    def section(number: int, body: bytes) -> bytes:
        return struct.pack(">IB", len(body) + 5, number) + body

    def sign_magnitude(value: int, size: int) -> int:
        return value if value >= 0 else (1 << (size - 1)) | -value

    identification = struct.pack(">HHBBB", 161, 0, 2, 1, 0) + struct.pack(
        ">HBBBBB", time.year, time.month, time.day, time.hour, time.minute, time.second) + bytes([0, 0])
    grid = (
        bytes([0]) + struct.pack(">I", COLUMNS * ROWS) + bytes([0, 0]) + struct.pack(">H", 0)  # template 3.0
        + bytes([6, 0]) + bytes(4) + bytes([0]) + bytes(4) + bytes([0]) + bytes(4)  # earth shape
        + struct.pack(">II", COLUMNS, ROWS) + bytes(8)
        + struct.pack(">II", sign_magnitude(round(NORTH * 1e6), 32), round((WEST % 360) * 1e6))
        + bytes([48])
        + struct.pack(">II", sign_magnitude(round((NORTH - (ROWS - 1) * STEP) * 1e6), 32),
                      round(((WEST + (COLUMNS - 1) * STEP) % 360) * 1e6))
        + struct.pack(">II", round(STEP * 1e6), round(STEP * 1e6))
        + bytes([0])  # scanning: west to east, north to south
    )
    packing = struct.pack(">I", COLUMNS * ROWS) + struct.pack(">H", 41) + struct.pack(">f", reference) \
        + struct.pack(">HH", 0, sign_magnitude(decimal, 16)) + bytes([bits, 0])
    body = (section(1, identification) + section(3, grid) + section(4, bytes(29)) + section(5, packing)
            + section(6, bytes([255])) + section(7, png.getvalue()) + b"7777")
    header = b"GRIB" + bytes([0, 0, 0, 2]) + struct.pack(">Q", 16 + len(body))
    return gzip.compress(header + body)


def rate_file(rates: dict) -> bytes:
    """MRMS PrecipRate: mm/h = (raw - 30) / 10, so raw 30 means dry."""
    return grib2({cell(*place): round(rate * 10 + 30) for place, rate in rates.items()},
                 background=30, bits=16, reference=-30.0, decimal=1)


def flag_file(flags: dict) -> bytes:
    """MRMS PrecipFlag: flag = raw - 3."""
    return grib2({cell(*place): flag + 3 for place, flag in flags.items()},
                 background=3, bits=8, reference=-3.0, decimal=0)


MIDTOWN, PARK_SLOPE = (40.75, -73.98), (40.67, -73.98)


# --- the radar reader ---------------------------------------------------------------


def test_signed_numbers_use_a_sign_bit():
    assert _signed(0x0001) == 1
    assert _signed(0x8001) == -1
    assert _signed(0x80000005, 32) == -5


def test_radar_files_are_read_and_cut_to_new_york():
    grid = read_grid(rate_file({MIDTOWN: 5.0}))
    assert grid.time == RADAR_TIME
    assert (grid.north, grid.west, grid.step) == (40.93, -74.28, 0.01)
    assert len(grid.values) == 46 and len(grid.values[0]) == 61
    row, col = round((40.93 - MIDTOWN[0]) / 0.01), round((MIDTOWN[1] + 74.28) / 0.01)
    assert grid.values[row][col] == pytest.approx(5.0)
    assert grid.values[0][0] == 0.0


def test_anything_that_is_not_an_mrms_file_is_refused():
    with pytest.raises(GribError):
        read_grid(b"<!DOCTYPE html><html>Moved</html>")
    with pytest.raises(GribError):
        read_grid(gzip.compress(b"GRIB\0\0\0\1" + bytes(8)))


# --- rain and snow ----------------------------------------------------------------


def test_wet_cells_carry_place_rate_and_kind():
    rates = read_grid(rate_file({MIDTOWN: 5.0, PARK_SLOPE: 0.05}))
    flags = read_grid(flag_file({MIDTOWN: 3}))
    cells, coverage = wet_cells(rates, flags)
    assert cells == [[-73.98, 40.75, 5.0, "snow"]]  # 0.05 mm/h counts as dry
    assert coverage == 1.0


@pytest.mark.parametrize(("flag", "kind"), [(1, "rain"), (10, "rain"), (91, "rain"), (3, "snow"),
                                            (6, "storm"), (96, "storm"), (7, "hail"), (-3, "rain")])
def test_precipitation_kinds(flag, kind):
    assert precipitation_kind(flag) == kind


@pytest.mark.parametrize(("rate", "word"), [(0.5, "light"), (2.5, "moderate"), (10, "heavy"), (60, "violent")])
def test_intensity(rate, word):
    assert intensity(rate) == word


class FakeServers:
    """NOAA and NWS for the tests: serves files by name, and answers "not
    modified" when a file hasn't changed since the last request."""

    def __init__(self, files: dict):
        self.files = files
        self.requests = []

    def __call__(self, url, state, now, accept="application/json"):
        name = next((key for key in self.files if key in url), None)
        self.requests.append(name or url)
        if name is None:
            raise ConnectionError(url)
        content = self.files[name]
        content = content if isinstance(content, bytes) else json.dumps(content).encode()
        state.fetched_at = now
        if state.etag == str(hash(content)):
            return Download(changed=False)
        state.etag = str(hash(content))
        return Download(changed=True, content=content)


def test_dry_radar_skips_the_rain_or_snow_file(session_factory):
    servers = FakeServers({"PrecipRate": rate_file({}), "PrecipFlag": flag_file({})})
    with session_factory() as session:
        assert fetch_radar(session, RADAR_TIME, download=servers) == "radar dry"
        assert servers.requests == ["PrecipRate"]
        stored = session.get(SourceData, "radar")
        assert stored.data_time == RADAR_TIME
        assert json.loads(stored.body)["cells"] == []
        # The same file again: nothing new to do.
        assert fetch_radar(session, RADAR_TIME + timedelta(minutes=4), download=servers) is None


def test_wet_radar_also_reads_what_is_falling(session_factory):
    servers = FakeServers({"PrecipRate": rate_file({MIDTOWN: 12.0}), "PrecipFlag": flag_file({MIDTOWN: 6})})
    with session_factory() as session:
        assert fetch_radar(session, RADAR_TIME, download=servers) == "radar 1 wet cells"
        assert json.loads(session.get(SourceData, "radar").body)["cells"] == [[-73.98, 40.75, 12.0, "storm"]]


# --- the forecast -------------------------------------------------------------------


def nws(name: str) -> dict:
    return json.loads((FIXTURES / "nws" / f"{name}.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize(("text", "kind"), [
    ("Sunny", "clear"), ("Clear", "clear"), ("Mostly Sunny", "partly"), ("Partly Cloudy", "partly"),
    ("Mostly Cloudy", "cloudy"), ("Cloudy", "cloudy"), ("Chance Light Rain", "rain"),
    ("Rain And Snow", "snow"), ("Chance Showers And Thunderstorms", "storm"), ("Patchy Fog", "fog"),
    ("Breezy", "wind"), ("Something New", "cloudy"),
])
def test_forecast_words_become_our_own_conditions(text, kind):
    assert condition(text) == kind


def test_the_hourly_forecast_keeps_the_hours_from_now_on():
    hours = parse_hourly_forecast(nws("hourly-manhattan"), FORECAST_NOW)
    first = hours[0]
    assert first["start"] == round(datetime(2026, 12, 21, 17, tzinfo=timezone.utc).timestamp())
    assert (first["temp_f"], first["condition"], first["wind_mph"]) == (50, "clear", 10)
    assert 0 <= first["wind_from"] < 360  # degrees, from NWS's compass words
    assert first["rain_chance"] == 0 and first["day"] is True
    later = parse_hourly_forecast(nws("hourly-manhattan"), FORECAST_NOW + timedelta(hours=3))
    assert later[0]["start"] == first["start"] + 3 * 3600


def test_one_area_failing_does_not_stop_the_others(session_factory):
    point = nws("points-manhattan")
    forecast_url = point["properties"]["forecastHourly"]
    servers = FakeServers({"40.7831,-73.9712": point, forecast_url: nws("hourly-manhattan")})
    # Only Manhattan answers; the other five fail.
    with session_factory() as session:
        note = fetch_forecasts(session, FORECAST_NOW, download=servers)
        assert note.startswith("forecast 1 updated, failed: Brooklyn")
        assert json.loads(session.get(SourceData, "forecast:manhattan").body)[0]["temp_f"] == 50
        # Next time: the forecast grid is remembered, the forecast unchanged.
        asked = len(servers.requests)
        fetch_forecasts(session, FORECAST_NOW + timedelta(minutes=30), download=servers)
        assert servers.requests[asked] == forecast_url


# --- /api/weather/now ---------------------------------------------------------------


@pytest.fixture
def weather_in_database(session_factory):
    point = nws("points-manhattan")
    servers = FakeServers({
        "PrecipRate": rate_file({MIDTOWN: 3.0}), "PrecipFlag": flag_file({MIDTOWN: 1}),
        "40.7831,-73.9712": point, point["properties"]["forecastHourly"]: nws("hourly-manhattan"),
    })
    with session_factory() as session:
        fetch_radar(session, RADAR_TIME, download=servers)
        fetch_forecasts(session, FORECAST_NOW, download=servers)


def test_weather_now_has_radar_with_its_age_and_the_next_hours(make_app, weather_in_database):
    body = make_app(RADAR_TIME + timedelta(minutes=3)).test_client().get("/api/weather/now").get_json()
    assert body["radar"]["cells"] == [[-73.98, 40.75, 3.0, "rain"]]
    assert body["radar"]["age_seconds"] == 180 and body["radar"]["stale"] is False
    areas = {area["id"]: area for area in body["areas"]}
    assert set(areas) == {slug for slug, *_ in AREAS}
    assert len(areas["manhattan"]["hours"]) == 12 and areas["manhattan"]["stale"] is False
    assert areas["brooklyn"]["hours"] == [] and areas["brooklyn"]["stale"] is True


def test_old_radar_is_marked_as_not_live(make_app, weather_in_database):
    body = make_app(RADAR_TIME + timedelta(minutes=16)).test_client().get("/api/weather/now").get_json()
    assert body["radar"]["stale"] is True


def test_weather_says_so_until_the_data_exists(make_app):
    response = make_app().test_client().get("/api/weather/now")
    assert response.status_code == 503


def test_areas_list_their_centers_for_the_map(make_app, weather_in_database):
    body = make_app(RADAR_TIME).test_client().get("/api/weather/now").get_json()
    manhattan = next(area for area in body["areas"] if area["id"] == "manhattan")
    assert manhattan["centers"][0] == [manhattan["lon"], manhattan["lat"]]
    assert [-74.0113, 40.7075] in manhattan["centers"]  # Lower Manhattan
