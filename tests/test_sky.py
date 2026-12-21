"""The clouds' logic (static/map/sky.js), run in V8 like test_fields.py:
clear sky, fair-weather clouds, rain clouds and snow clouds."""

import json
import os
from pathlib import Path

import pytest

if os.environ.get("CI"):
    import py_mini_racer  # in CI these tests must run, never skip
else:
    py_mini_racer = pytest.importorskip("py_mini_racer", reason="pip install -r requirements-dev.txt")

STATIC = Path(__file__).resolve().parents[1] / "nyc_pulse" / "web" / "static" / "map"
MIDTOWN_VIEW = "[-74.02, 40.70, -73.93, 40.78]"


@pytest.fixture(scope="module")
def js():
    source = (STATIC / "sky.js").read_text(encoding="utf-8")
    source = source.replace("export const ", "const ").replace("export function ", "function ")
    with py_mini_racer.MiniRacer() as ctx:
        ctx.eval(source)

        def run(code):
            return json.loads(ctx.eval(f"JSON.stringify((() => {{ {code} }})())"))

        yield run


def scene(js, hour, cells="[]", zoom=13, stale=False, seconds=1_800_000_000):
    return js(f"return skyScene({{hour: {json.dumps(hour)}, cells: {cells}, step: 0.01, view: {MIDTOWN_VIEW},"
              f" seconds: {seconds}, zoom: {zoom}, stale: {json.dumps(stale)}}})")


def test_clear_sky_means_no_clouds(js):
    assert scene(js, {"text": "Sunny", "condition": "clear"})["clouds"] == []
    assert scene(js, {"text": "Clear", "condition": "clear"})["clouds"] == []


def test_the_forecast_words_set_how_cloudy_it_is(js):
    covers = js("""return ["Sunny", "Mostly Sunny", "Partly Cloudy", "Partly Sunny", "Mostly Cloudy", "Cloudy"]
                   .map((text) => skyCover({text}))""")
    assert covers == sorted(covers) and covers[0] == 0 and covers[-1] >= 0.9
    assert js('return skyCover({text: "Chance Light Rain"})') >= 0.9
    few = len(scene(js, {"text": "Mostly Sunny"})["clouds"])
    many = len(scene(js, {"text": "Mostly Cloudy"})["clouds"])
    assert 0 < few < many
    assert all(c["shade"] == 0 and c["fall"] == 0 for c in scene(js, {"text": "Mostly Cloudy"})["clouds"])


def test_everyone_sees_the_same_clouds_and_they_drift_with_the_wind(js):
    hour = {"text": "Partly Cloudy", "wind_from": 270, "wind_mph": 10}  # a west wind
    first = scene(js, hour)["clouds"]
    assert scene(js, hour)["clouds"] == first  # same time, same clouds: nothing random per visit
    later = scene(js, hour, seconds=1_800_000_060)["clouds"]
    # A cloud seen in both moments moved east (x grows), not north or south.
    by_seed = {c["seed"]: c for c in first}
    moved = [(c["x"] - by_seed[c["seed"]]["x"], c["y"] - by_seed[c["seed"]]["y"]) for c in later if c["seed"] in by_seed]
    assert moved and all(dx > 0 and abs(dy) < 1e-6 for dx, dy in moved)
    east, north = js("return windDrift({wind_from: 0, wind_mph: 10})")  # a north wind blows south
    assert north < 0 and abs(east) < 1e-9


def test_rain_clouds_sit_over_the_radar_and_get_darker_with_heavier_rain(js):
    cells = "[[-73.985, 40.75, 1.0, 'rain'], [-73.90, 40.75, 12.0, 'rain'], [-73.80, 40.75, 70, 'rain']]"
    clouds = js(f"return rainClouds({cells}, 0.01)")
    assert [c["level"] for c in sorted(clouds, key=lambda c: c["x"])] == [1, 3, 4]
    looks = js(f"return rainClouds({cells}, 0.01).sort((a, b) => a.x - b.x).map(cloudLook)")
    shades = [look["shade"] for look in looks]
    falls = [look["fall"] for look in looks]
    assert shades == sorted(shades) and falls == sorted(falls) and shades[0] > 0
    # Each cloud stays within about a kilometer of its rain.
    x, y = js("return toMeters(-73.985, 40.75)")
    light = min(clouds, key=lambda c: c["x"])
    assert abs(light["x"] - x) < 1500 and abs(light["y"] - y) < 1500


def test_white_clouds_stay_out_of_the_storm(js):
    cells = "[[-73.985, 40.74, 12.0, 'rain'], [-73.955, 40.74, 60.0, 'rain']]"
    clouds = scene(js, {"text": "Mostly Cloudy"}, cells)["clouds"]
    rain = [c for c in clouds if c["fall"] > 0]
    white = [c for c in clouds if c["fall"] == 0]
    assert len(rain) == 2
    assert all((w["x"] - r["x"]) ** 2 + (w["y"] - r["y"]) ** 2 > 3000 ** 2 for w in white for r in rain)


def test_snow_clouds_are_their_own_kind(js):
    cloud, = js("return rainClouds([[-73.98, 40.75, 2.0, 'snow'], [-73.97, 40.75, 1.0, 'snow']], 0.01)")
    assert cloud["snow"] is True
    look = js("return cloudLook({level: 2, snow: true})")
    assert look["snow"] is True and look["fall"] > 0


def test_old_radar_never_shows_as_rain_now(js):
    cells = "[[-73.985, 40.75, 10.0, 'rain']]"
    fresh = scene(js, {"text": "Rain"}, cells)["clouds"]
    old = scene(js, {"text": "Rain"}, cells, stale=True)["clouds"]
    assert any(c["fall"] > 0 for c in fresh)
    assert not any(c["fall"] > 0 for c in old)


def test_clouds_fade_when_zoomed_in_close(js):
    fades = js("return [12, 14, 15, 16.5, 17.5].map(zoomFade)")
    assert fades[0] == fades[1] == 1 and fades == sorted(fades, reverse=True) and fades[-1] < 0.3
    assert scene(js, {"text": "Cloudy"}, zoom=17)["fade"] < 0.3


def test_the_dev_weather_switch_covers_every_case(js):
    for kind in ("clear", "cloudy", "rain", "snow"):
        demo = js(f"return demoWeather({json.dumps(kind)}, 1800000000)")
        assert demo["radar"]["stale"] is False
        assert bool(demo["radar"]["cells"]) == (kind in ("rain", "snow"))
