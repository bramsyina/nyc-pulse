"""The layers menu (static/map/layers.js) and what each switch hides, run in V8
like test_sky.py. The map itself is a small stand-in that remembers which
layers are visible."""

import json
import os
import re
from pathlib import Path

import pytest

if os.environ.get("CI"):
    import py_mini_racer  # in CI these tests must run, never skip
else:
    py_mini_racer = pytest.importorskip("py_mini_racer", reason="pip install -r requirements-dev.txt")

MAP = Path(__file__).resolve().parents[1] / "nyc_pulse" / "web" / "static" / "map"

STAND_INS = """
class ForestLayer { configure(options) { this.options = options; } }
const TREES_FROM_ZOOM = 14.8;
class FakeMap {
  constructor() { this.visible = {}; }
  addSource() {} addLayer(layer) { this.visible[layer.id] = layer.layout?.visibility === "visible"; } addImage() {}
  setLayoutProperty(id, name, value) { this.visible[id] = value === "visible"; }
  setPaintProperty(id, name, value) { (this.paint ??= {})[id + " " + name] = JSON.stringify(value); }
}
"""


def script(name):
    source = (MAP / name).read_text(encoding="utf-8")
    source = re.sub(r"^import [^;]+;$", "", source, flags=re.MULTILINE)  # the test gives stand-ins instead
    return re.sub(r"^export ", "", source, flags=re.MULTILINE)


@pytest.fixture(scope="module")
def js():
    with py_mini_racer.MiniRacer() as ctx:
        ctx.eval(STAND_INS + script("layers.js") + script("city.js"))

        def run(code):
            return json.loads(ctx.eval(f"JSON.stringify((() => {{ {code} }})())"))

        yield run


ALL_ON = {"trains": True, "bikes": True, "buses": True, "weather": True, "events": True, "buildings": True, "trees": True}


def test_everything_is_on_for_a_new_visitor(js):
    assert js("return readLayers(null)") == ALL_ON
    assert js("return readLayers('')") == ALL_ON


def test_switched_off_layers_are_remembered(js):
    assert js("return writeLayers({...readLayers(null), bikes: false, trees: false})") == "bikes,trees"
    assert js("return readLayers('bikes,trees')") == {**ALL_ON, "bikes": False, "trees": False}


def test_odd_or_old_stored_text_is_harmless(js):
    assert js("return readLayers('bananas,,TREES,<script>')") == ALL_ON


def test_the_menu_has_a_switch_for_every_layer_and_nothing_else(js, make_app):
    page = make_app().test_client().get("/").get_data(as_text=True)
    assert re.findall(r'data-layer="(\w+)"', page) == js("return LAYERS")


def city(js, settings):
    # load() is async; its layers are what counts here, so mark it ready by hand.
    return js(f"""
      const map = new FakeMap();
      const c = new City(map, {{}});
      c.forest = new ForestLayer(); c.ready = true;
      c.configure({json.dumps(settings)});
      return {{ visible: map.visible, paint: map.paint, forest: c.forest.options }};
    """)


def test_buildings_and_trees_switch_separately(js):
    both = city(js, {"world": "street", "buildings": True, "trees": True})
    assert all(both["visible"].values()) and both["forest"]["visible"]

    no_buildings = city(js, {"world": "street", "buildings": False, "trees": True})
    assert not no_buildings["visible"]["st-city-buildings"]
    assert no_buildings["visible"]["st-city-canopy"] and no_buildings["forest"]["visible"]

    no_trees = city(js, {"world": "street", "buildings": True, "trees": False})
    assert no_trees["visible"]["st-city-buildings"]
    assert not no_trees["visible"]["st-city-canopy"] and not no_trees["forest"]["visible"]


def test_the_city_never_shows_underground(js):
    assert not any(city(js, {"world": "underground", "buildings": True, "trees": True})["visible"].values())


def test_park_woods_are_never_bald(js):
    # Low graphics can run out of trees in park woods, so their soft canopy must stay.
    low = city(js, {"world": "street", "graphics": "low"})["paint"]["st-city-canopy circle-opacity"]
    high = city(js, {"world": "street", "graphics": "high"})["paint"]["st-city-canopy circle-opacity"]
    assert '["has","f"]' in low and '["has","f"]' not in high


def test_every_building_look_has_its_own_colors(js):
    # "soft" once had no palette by that name and quietly showed "era".
    choices = json.loads(re.search(r"city: (\[[^\]]+\])", (MAP / "app.js").read_text(encoding="utf-8")).group(1))
    colors = [city(js, {"world": "street", "look": look})["paint"]["st-city-buildings fill-extrusion-color"] for look in choices]
    assert len(set(colors)) == len(choices) == 3


def test_every_switch_reaches_its_layer():
    app = (MAP / "app.js").read_text(encoding="utf-8")
    for wiring in ("visible: shown.trains", "visible: shown.bikes", "visible: shown.weather",
                   "buildings: shown.buildings", "trees: shown.trees"):
        assert wiring in app


@pytest.fixture(scope="module")
def forest():
    """forest.js on its own, with a clock that jumps 1 ms per look."""
    with py_mini_racer.MiniRacer() as ctx:
        ctx.eval("""
          let clock = 0; const performance = { now: () => (clock += 1) };
          const ORIGIN = [0, 0], mercatorX = (lon) => lon, mercatorY = (lat) => lat, compile = () => null;
          const tree = (i, p) => ({ properties: p, geometry: { coordinates: [-74 + i * 1e-4, 40.7] } });
          function readAll(trees, graphics) {
            const layer = new ForestLayer();
            layer.map = { querySourceFeatures: () => trees, getCenter: () => ({ lng: -74, lat: 40.7 }) };
            layer.options.graphics = graphics;
            layer.startReading();
            let frames = 0;
            while (layer.reading) { layer.readSome(); frames += 1; }
            const kinds = [];
            for (let n = 0; n < layer.count; n++) kinds.push(layer.data[n * FLOATS + 3]);
            return { count: layer.count, frames, kinds };
          }
        """ + script("forest.js"))

        def run(code):
            return json.loads(ctx.eval(f"JSON.stringify((() => {{ {code} }})())"))

        yield run


def test_every_tree_is_read_once_over_several_frames(forest):
    result = forest("""const trees = Array.from({length: 5000}, (_, i) => tree(i, {s: 1, k: 2, g: 0}));
                       return readAll([...trees, ...trees.slice(0, 700)], "high")""")  # some came from two tiles
    assert result["count"] == 5000
    assert result["frames"] > 1  # never all at once: that would freeze the map for a moment


def test_far_trees_without_a_kind_still_get_a_shape(forest):
    # In a tilted view the far half of Central Park comes from zoom-14 tiles: it once had no trees at all.
    trees = "[tree(1, {s: 1, k: 3, g: 0}), tree(2, {s: 1}), tree(3, {s: 1, k: 2, g: 1, f: 1})]"
    high = forest(f"return readAll({trees}, 'high')")
    assert high["count"] == 3 and high["kinds"][:2] == [3, 2]  # near ones first
    assert high["kinds"][2] in (0, 1)
    low = forest(f"return readAll({trees}, 'low')")
    assert low["kinds"] == [3, 2]  # Low: no far trees


def test_only_the_farthest_trees_are_missed_when_there_are_too_many(forest):
    # The far tiles can come first in the list. They once used up the limit, and the near
    # half of Central Park went bald.
    result = forest("""
      const row = (n, lon) => Array.from({length: n}, (_, i) => ({ properties: { s: 1 },
        geometry: { coordinates: [lon + i * 1e-6, 40.7] } }));
      const layer = new ForestLayer();
      const trees = [...row(50000, -73.9), ...row(20000, -73.98)]; // 8 km away, then 2 km away
      layer.map = { querySourceFeatures: () => trees, getCenter: () => ({ lng: -74, lat: 40.7 }) };
      layer.startReading();
      while (layer.reading) layer.readSome();
      let near = 0;
      for (let n = 0; n < layer.count; n++) near += layer.data[n * FLOATS] < -73.95;
      return { count: layer.count, near };""")
    assert result == {"count": 60000, "near": 20000}


def test_no_trees_at_all(forest):
    assert forest("return readAll([], 'high')")["count"] == 0


def test_the_city_reaches_the_horizon():
    """A tilted view takes its far tiles from smaller zooms. A building layer or source
    that starts at zoom 14 would skip those, and the city would stop halfway."""
    source = (MAP / "city.js").read_text(encoding="utf-8")
    assert re.findall(r'addSource\("([\w-]+)", \{ \.\.\.common, minzoom: ([\w.]+), maxzoom: ([\w.]+)', source) == [
        ("city", "info.minzoom", "info.maxzoom")]
    buildings = source[source.index('id: "st-city-buildings"'):source.index("}, this.buildingsBefore)")]
    assert "minzoom" not in buildings
