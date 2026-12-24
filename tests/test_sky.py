"""The weather's logic at street level (static/map/sky.js), run in V8 like test_fields.py:
shadows from the forecast, rain and snow only where the radar sees them. The last tests
check that the legend and "less motion" are connected, and that no old look is left."""

import json
import os
import re
from pathlib import Path

import pytest

if os.environ.get("CI"):
    import py_mini_racer  # in CI these tests must run, never skip
else:
    py_mini_racer = pytest.importorskip("py_mini_racer", reason="pip install -r requirements-dev.txt")

WEB = Path(__file__).resolve().parents[1] / "nyc_pulse" / "web"
STATIC = WEB / "static" / "map"


def read(name):
    return (STATIC / name).read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def js():
    source = read("sky.js").replace("export const ", "const ").replace("export function ", "function ")
    with py_mini_racer.MiniRacer() as ctx:
        ctx.eval(source)

        def run(code):
            return json.loads(ctx.eval(f"JSON.stringify((() => {{ {code} }})())"))

        yield run


def wet_points(js, cells):
    """The soft radar picture as a list of {x, y, wet, tint, fall, snow}; x and y in cells from the first cell."""
    return js(f"""
        const cells = {json.dumps(cells)};
        const field = wetField(cells, 0.01);
        if (!field) return [];
        const points = [];
        for (let row = 0; row < field.height; row++) for (let col = 0; col < field.width; col++) {{
          const [wet, tint, fall, snow] = field.data.slice((row * field.width + col) * 4, (row * field.width + col + 1) * 4);
          const lon = field.west + ((col + 0.5) / field.width) * (field.east - field.west);
          const lat = field.south + ((row + 0.5) / field.height) * (field.north - field.south);
          if (wet) points.push({{ x: (lon - cells[0][0]) / 0.01, y: (lat - cells[0][1]) / 0.01, wet: wet / 255, tint: tint / wet, fall: fall / wet, snow: snow / wet }});
        }}
        return points;""")


# --- shadows ---


def test_a_clear_sky_has_no_shadows(js):
    assert js('return ["Sunny", "Clear"].map((text) => shadeAmount(skyCover({text})))') == [0, 0]
    assert js("return shadeAmount(skyCover(null))") == 0  # no forecast: don't make one up


def test_the_forecast_words_set_how_much_shade_there_is(js):
    covers = js("""return ["Sunny", "Mostly Sunny", "Partly Cloudy", "Partly Sunny", "Mostly Cloudy", "Cloudy"]
                   .map((text) => skyCover({text}))""")
    assert covers == sorted(covers) and covers[0] == 0 and covers[-1] >= 0.9
    assert js('return skyCover({text: "Chance Light Rain"})') >= 0.9
    shade = js(f"return {covers}.map((cover) => shadeAmount(cover))")
    assert shade == sorted(shade) and shade[1] < shade[-1] < 0.5  # overcast, and still most of the city is bright
    # While it rains somewhere, the shade around it stays light, so the wet area stands out.
    assert js("return shadeAmount(1, true)") < js("return shadeAmount(1)") * 0.6


def test_the_right_part_of_the_city_lies_in_shade(js):
    # Lay the two noise pictures over each other like skylayer.js does, and count.
    shares = js("""
        const size = 128, tile = noiseTile(size), amounts = [0.12, 0.25, 0.45];
        const at = (x, y, channel) => tile[(((Math.floor(y) % size) + size) % size * size + ((Math.floor(x) % size) + size) % size) * 2 + channel] / 255;
        const counts = amounts.map(() => 0);
        let n = 0;
        for (let y = 0; y < 700; y += 3) for (let x = 0; x < 700; x += 3, n++) {
          const value = SHADE_MIX[0] * at(x, y, 0) + SHADE_MIX[1] * at(1.3 * x + 0.9 * y, 1.3 * y - 0.9 * x, 1);
          amounts.forEach((amount, i) => { if (value > shadeFrom(amount)) counts[i]++; });
        }
        return counts.map((count) => count / n);""")
    for share, amount in zip(shares, [0.12, 0.25, 0.45]):
        assert abs(share - amount) < 0.05
    assert js("return shadeFrom(0)") > 1  # nowhere


def test_the_shadow_pattern_has_no_seams_and_is_the_same_for_everyone(js):
    seam, inside, unrelated, same = js("""
        const size = 128, tile = noiseTile(size), again = noiseTile(size);
        const step = (from, to) => { let sum = 0; for (let y = 0; y < size; y++) sum += Math.abs(tile[(y * size + from) * 2] - tile[(y * size + to) * 2]); return sum / size; };
        const steps = Array.from({ length: size - 1 }, (_, col) => step(col, col + 1));
        return [step(size - 1, 0), steps.reduce((a, b) => a + b) / steps.length, step(0, size / 2), tile.every((value, i) => value === again[i])];""")
    assert seam < 1.5 * inside < unrelated / 2  # from the last column to the first is a step like any other
    assert same is True


def test_shadows_drift_with_the_wind(js):
    east, north = js("return windDrift({wind_from: 270, wind_mph: 10})")  # a west wind blows east
    assert east > 0 and abs(north) < 1e-9
    east, north = js("return windDrift({wind_from: 0, wind_mph: 10})")  # a north wind blows south
    assert north < 0 and abs(east) < 1e-9
    assert js("return Math.hypot(...windDrift({wind_mph: 20})) > Math.hypot(...windDrift({wind_mph: 10}))") is True


def test_rain_leans_the_way_the_wind_blows_but_only_slightly(js):
    # Looking north, a west wind pushes the rain to the right of the screen; looking south, to the left.
    assert js("return rainLean([10, 0], 0)") > 0 > js("return rainLean([10, 0], 180)")
    assert js("return Math.max(...[0, 45, 90, 200, 300].map((bearing) => Math.abs(rainLean([25, 10], bearing))))") <= 0.27


# --- rain and snow ---


def test_harder_rain_looks_harder(js):
    levels = js("return [0.05, 0.1, 1, 2.5, 7.6, 20, 50, 200].map((rate) => smoothLevel(rate))")
    assert levels == sorted(levels) and levels[:2] == [0, 1] and levels[-2:] == [4, 4]
    for snow in ("false", "true"):
        looks = js(f"return [1, 2, 3, 4].map((level) => fallLook(level, {snow}))")
        falls, tints = ([look[key] for look in looks] for key in ("fall", "tint"))
        assert all(b >= 1.35 * a for a, b in zip(falls, falls[1:]))  # you see the level mostly in how much falls
        assert tints == sorted(tints) and tints[-1] <= 0.25  # the heaviest rain still leaves three quarters of the city's light


def test_light_rain_and_snow_leave_the_city_its_colors(js):
    for kind, light, violent in (("false", 1.0, 60), ("true", 0.5, 25)):
        tint = f"return [{light}, {violent}].map((rate) => fallLook(smoothLevel(rate, {kind}), {kind}).tint)"
        gentle, strong = js(tint)
        assert 0 < gentle <= 0.06 and gentle < strong / 3


def test_rain_only_falls_where_the_radar_sees_it(js):
    cells = [[-73.98 + i * 0.01, 40.75 + j * 0.01, 8, "rain"] for i in range(4) for j in range(3)] + [[-73.90, 40.70, 1, "rain"]]
    starts = js("return RAINS_FROM[0]")
    raining = [p for p in wet_points(js, cells) if p["wet"] >= starts]
    assert raining
    places = [((lon + 73.98) / 0.01, (lat - 40.75) / 0.01) for lon, lat, *_ in cells]
    for p in raining:  # never more than about half a cell (400 m) outside a wet one
        assert min(max(abs(p["x"] - x), abs(p["y"] - y)) - 0.5 for x, y in places) <= 0.6
    for x, y in places:  # and every wet cell gets its rain, also a lonely one
        assert any(abs(p["x"] - x) < 0.3 and abs(p["y"] - y) < 0.3 for p in raining)


def test_the_edge_of_the_rain_is_soft(js):
    cells = [[-73.98 + i * 0.01, 40.75 + j * 0.01, 60, "rain"] for i in range(6) for j in range(6)]
    row = sorted((p["x"], p["wet"]) for p in wet_points(js, cells) if abs(p["y"] - 2.25) < 0.01)
    assert row[0][1] < 0.05 and max(wet for _, wet in row) > 0.98
    # From dry to wet takes more than a whole cell (1 km), so you never see the radar's squares.
    halfway = [x for x, wet in row if 0.05 < wet < 0.95 and x < 2.5]
    assert max(halfway) - min(halfway) > 1


def test_the_look_follows_how_hard_it_rains_there(js):
    light, heavy = (max(wet_points(js, [[-73.98, 40.75, rate, "rain"]]), key=lambda p: p["wet"]) for rate in (1.0, 20.0))
    assert light["fall"] < 0.5 < heavy["fall"] and light["tint"] < heavy["tint"]
    assert light["snow"] == heavy["snow"] == 0


def test_snow_is_its_own_kind(js):
    points = wet_points(js, [[-73.98, 40.75, 2.0, "snow"], [-73.90, 40.75, 2.0, "rain"]])
    assert all(p["snow"] == 1 for p in points if p["x"] < 2.5)
    assert all(p["snow"] == 0 for p in points if p["x"] > 5.5)


def test_old_radar_never_shows_as_rain_now(js):
    radar = {"stale": False, "step": 0.01, "cells": [[-73.98, 40.75, 10.0, "rain"], [-73.97, 40.75, 0.02, "rain"]]}
    assert js(f"return cellsToDraw({json.dumps(radar)})") == radar["cells"][:1]  # and next to nothing isn't rain
    assert js(f"return cellsToDraw({json.dumps({**radar, 'stale': True})})") == []
    assert js("return cellsToDraw(null)") == []
    assert js("return wetField([], 0.01)") is None


def test_the_dev_weather_switch_covers_every_case(js):
    for kind in ("clear", "cloudy", "rain", "snow"):
        demo = js(f"return demoWeather({json.dumps(kind)}, 1800000000)")
        assert demo["radar"]["stale"] is False
        assert bool(demo["radar"]["cells"]) == (kind in ("rain", "snow"))


# --- everything connected ---


def test_no_old_look_is_left():
    page = (WEB / "templates" / "map.html").read_text(encoding="utf-8")
    assert 'data-look="weather"' not in page  # one weather, no switch
    everything = page + "".join(path.read_text(encoding="utf-8") for path in [*STATIC.glob("*.js"), *STATIC.glob("*.css")])
    assert not re.search(r"puffy|sticker|painterly|wisp|u_mist|SKY_LOOKS|clouds\.js", everything)


def test_shade_and_snow_are_never_lilac():
    colors = re.findall(r"const vec3 \w+ = vec3\(([\d., ]+)\)", read("skylayer.js"))
    assert len(colors) == 3
    for color in colors:
        red, green, blue = map(float, color.split(","))
        assert red < green < blue  # lilac has more red than green


def test_the_legend_shows_every_step():
    words = json.loads(re.search(r"LEGEND = (\[.*?\]);", read("weather.js")).group(1))
    assert words == ["light", "moderate", "heavy", "violent"]
    styles = read("map.css")
    assert all(f".wx-swatch-{word} {{" in styles for word in words)


def test_less_motion_keeps_shadows_and_rain_still():
    assert re.search(r"weather\?\.configure\(\{[^}]*still: reducedMotion\.matches", read("app.js"))
    assert "still: this.settings.still" in read("weather.js")
    layer = read("skylayer.js")
    assert "if (!this.options.visible || this.options.still) return false;" in layer  # no repainting
    assert layer.index("if (still) return;") < layer.index("this.time = (this.time + seconds)")  # and time stands still
