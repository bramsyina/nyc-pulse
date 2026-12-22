"""Where rising to street level lands (static/map/landing.js), run in V8 like test_sky.py."""

import json
import os
from pathlib import Path

import pytest

if os.environ.get("CI"):
    import py_mini_racer  # in CI these tests must run, never skip
else:
    py_mini_racer = pytest.importorskip("py_mini_racer", reason="pip install -r requirements-dev.txt")

MAP = Path(__file__).resolve().parents[1] / "nyc_pulse" / "web" / "static" / "map"
UNDERGROUND = {"center": [-73.958, 40.712], "zoom": 12.6}
STREET = {"center": [-73.99, 40.728], "zoom": 15.2}


def land(center, zoom):
    source = (MAP / "landing.js").read_text(encoding="utf-8").replace("export function", "function")
    with py_mini_racer.MiniRacer() as ctx:
        ctx.eval(source)
        view = {"center": center, "zoom": zoom}
        return json.loads(ctx.eval(f"JSON.stringify(landingCenter({json.dumps(view)}, {json.dumps(UNDERGROUND)}, {json.dumps(STREET)}))"))


def test_a_first_rise_lands_in_manhattan():
    assert land(UNDERGROUND["center"], UNDERGROUND["zoom"]) == STREET["center"]
    assert land([-73.9580001, 40.7120001], 12.62) == STREET["center"]  # the map rounds a little


def test_a_place_the_visitor_picked_is_kept():
    assert land([-73.83, 40.76], 12.6) == [-73.83, 40.76]  # dragged to Queens
    assert land(UNDERGROUND["center"], 14.5) == UNDERGROUND["center"]  # zoomed in on Williamsburg


def test_the_switch_uses_it_with_and_without_motion():
    app = (MAP / "app.js").read_text(encoding="utf-8")
    switch = app[app.index("async function switchWorld()"):app.index("// --- panels")]
    assert switch.count("landingCenter(") == 1
    assert switch.count("center: landing") == 2  # the crossfade and the full transition
