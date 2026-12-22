"""The map's weather helpers (static/map/fields.js), run in V8 like test_motion.py.

They turn radar cells into smooth rain fields, pick the forecast area the map
is looking at, and write the "3 min ago" / "18 min old" notes.
"""

import json
import os
from pathlib import Path

import pytest

if os.environ.get("CI"):
    import py_mini_racer  # in CI these tests must run, never skip
else:
    py_mini_racer = pytest.importorskip("py_mini_racer", reason="pip install -r requirements-dev.txt")

STATIC = Path(__file__).resolve().parents[1] / "nyc_pulse" / "web" / "static" / "map"


@pytest.fixture(scope="module")
def js():
    source = (STATIC / "fields.js").read_text(encoding="utf-8")
    source = source.replace("export const ", "const ").replace("export function ", "function ")
    with py_mini_racer.MiniRacer() as ctx:
        ctx.eval(source)

        def run(code):
            return json.loads(ctx.eval(f"JSON.stringify((() => {{ {code} }})())"))

        yield run


def test_levels_follow_the_usual_rain_words(js):
    assert js("return [0.05, 0.1, 2.5, 7.6, 50].map(levelOf)") == [0, 1, 2, 3, 4]
    assert js("return [0.5, 3, 10, 60].map(intensityWord)") == ["light", "moderate", "heavy", "violent"]


def test_snow_is_heavy_sooner_than_rain(js):
    assert js("return [0.5, 1, 4.9, 5, 60].map((rate) => intensityWord(rate, 'snow'))") == ["light", "moderate", "moderate", "heavy", "heavy"]


def test_a_square_is_cut_where_the_rate_crosses_the_threshold(js):
    # Only the south-west corner is wet (4 mm/h): the piece is a triangle that
    # reaches halfway along both edges for a threshold of 2.
    ring = js("return clipSquare([[0, 0, 4], [1, 0, 0], [1, 1, 0], [0, 1, 0]], 2)")
    assert ring == [[0, 0], [0.5, 0], [0, 0.5], [0, 0]]
    assert js("return clipSquare([[0, 0, 1], [1, 0, 0], [1, 1, 0], [0, 1, 0]], 2)") is None
    assert len(js("return clipSquare([[0, 0, 3], [1, 0, 3], [1, 1, 3], [0, 1, 3]], 2)")) == 5  # the whole square


def test_one_wet_cell_makes_a_closed_field_around_it(js):
    fields = js("return rainFields([[-73.98, 40.75, 3.0, 'rain']], 0.01)")
    pieces = fields["features"]
    # Four grid squares touch the cell; each holds a piece of level 1 and 2.
    assert sorted({p["properties"]["level"] for p in pieces}) == [1, 2]
    assert all(p["properties"]["kind"] == "rain" for p in pieces)
    for piece in pieces:
        ring = piece["geometry"]["coordinates"][0]
        assert ring[0] == ring[-1]
        for lon, lat in ring:
            assert abs(lon + 73.98) <= 0.01 + 1e-9 and abs(lat - 40.75) <= 0.01 + 1e-9


def test_rain_and_snow_make_separate_fields(js):
    kinds = js("""return rainFields([[-73.98, 40.75, 1, 'rain'], [-73.95, 40.70, 1, 'snow']], 0.01)
                    .features.map(f => f.properties.kind)""")
    assert set(kinds) == {"rain", "snow"}


def test_no_rain_means_no_fields(js):
    assert js("return rainFields([], 0.01).features") == []


def test_the_map_picks_the_area_by_its_nearest_center(js):
    areas = json.dumps([
        {"id": "manhattan", "lon": -73.9712, "lat": 40.7831, "centers": [[-73.9712, 40.7831], [-74.0113, 40.7075]]},
        {"id": "jersey-city", "lon": -74.0431, "lat": 40.7178},
    ])
    # Lower Manhattan: closer to Jersey City's forecast point than to Central
    # Park's, but Manhattan's downtown center wins.
    assert js(f"return nearestArea({areas}, [-74.005, 40.712]).id") == "manhattan"
    assert js(f"return nearestArea({areas}, [-74.05, 40.72]).id") == "jersey-city"


def test_rain_here_takes_the_wettest_cell_nearby(js):
    cells = json.dumps([[-73.99, 40.735, 1.2, "rain"], [-73.98, 40.735, 6.5, "storm"], [-73.80, 40.70, 30, "rain"]])
    assert js(f"return rainHere({cells}, [-73.985, 40.735])") == {"rate": 6.5, "kind": "storm"}
    assert js(f"return rainHere({cells}, [-74.2, 40.6])") is None


def test_age_notes(js):
    assert js("return [30, 180, 3700, null].map(agoText)") == ["just now", "3 min ago", "1 h ago", "time unknown"]
    assert js("return [1080, 7200].map(oldText)") == ["18 min old", "2 h old"]
