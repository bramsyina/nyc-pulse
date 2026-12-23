"""The corridors on the map (static/map/corridors.js), run in V8 like test_layers.py: what shows
when, the flow, which line a tap means, and words that never claim more than we know."""

import json
import os
import re
from pathlib import Path

import pytest

if os.environ.get("CI"):
    import py_mini_racer  # in CI these tests must run, never skip
else:
    py_mini_racer = pytest.importorskip("py_mini_racer", reason="pip install -r requirements-dev.txt")

STATIC = Path(__file__).resolve().parents[1] / "nyc_pulse" / "web" / "static"
SCRIPT = (STATIC / "map" / "corridors.js").read_text(encoding="utf-8")

STAND_INS = """
const BUSES_FROM_ZOOM = 13.3;
class FakeMap {
  constructor() { this.visible = {}; this.paint = {}; this.zoom = 11; }
  addSource() {} getSource() { return { setData() {} }; } getZoom() { return this.zoom; }
  addLayer(layer) { this.visible[layer.id] = layer.layout.visibility === "visible"; }
  setLayoutProperty(id, name, value) { this.visible[id] = value === "visible"; }
  getLayoutProperty(id) { return this.visible[id] ? "visible" : "none"; }
  setPaintProperty(id, name, value) { this.paint[id + " " + name] = value; }
  project([x, y]) { return { x, y }; }
  queryRenderedFeatures() { return this.found; }
}
// The panel's text, without a browser: every el() just remembers its words.
const el = (tag, attributes = {}, ...children) => [attributes.text, ...children].flat(9).filter(Boolean);
const make = (settings) => {
  const map = new FakeMap();
  const c = new Corridors(map, { getJSON: () => new Promise(() => {}), el, panel: {}, onView() {} });
  c.configure({ world: "street", visible: true, graphics: "high", still: false, ...settings });
  return c;
};
const showing = (c) => Object.keys(c.map.visible).filter((id) => c.map.visible[id]).map((id) => id.replace("st-corridor-", "")).sort();
"""


@pytest.fixture(scope="module")
def js():
    source = re.sub(r"^import [^;]+;$", "", SCRIPT, flags=re.MULTILINE)
    source = re.sub(r"^export ", "", source, flags=re.MULTILINE)
    with py_mini_racer.MiniRacer() as ctx:
        ctx.eval(source + STAND_INS)
        yield lambda code: json.loads(ctx.eval(f"JSON.stringify((() => {{ {code} }})())"))


def test_far_away_the_corridors_are_quiet_lines_with_a_flow(js):
    assert js("return showing(make())") == ["flow", "quiet"]


def test_the_layers_menu_and_the_underground_switch_them_off(js):
    assert js("return showing(make({ visible: false }))") == []
    assert js("return showing(make({ world: 'underground' }))") == []


def test_no_moving_flow_on_low_graphics_or_when_someone_prefers_less_motion(js):
    assert js("return showing(make({ graphics: 'low' }))") == ["quiet"]
    assert js("return showing(make({ still: true }))") == ["quiet"]


def test_the_view_replaces_the_quiet_lines_and_ends_when_you_go_underground(js):
    assert js("const c = make(); c.view = true; c.configure({}); return showing(c)") == ["casing", "line", "number", "tap"]
    assert js("const c = make(); c.view = true; c.configure({ world: 'underground' }); return [showing(c), c.view]") == [[], False]
    assert js("const c = make({ visible: false }); c.view = true; c.configure({}); return showing(c)") == ["casing", "line", "number", "tap"], (
        "the view is something you ask for, so it also works with the buses switched off")


def test_the_flow_only_runs_when_you_can_see_it(js):
    moving = "const c = make(); c.lines = new Map(); c.map.zoom = %s; return c.tick(1000)"
    assert js(moving % 11) is True
    assert js(moving % 15) is False


def test_the_flow_pattern_always_has_the_same_length_and_moves_forward(js):
    patterns = js("return Array.from({ length: FLOW_STEPS }, (_, i) => flowDash(i))")
    assert all(abs(sum(p) - 28) < 1e-9 and min(p) >= 0 for p in patterns)
    assert js("return flowDash(FLOW_STEPS)") == patterns[0]
    starts = [p[1] for p in patterns if p[0] == 0 and p[2] == 5]
    assert starts == sorted(starts) and starts[1] > starts[0], "the dash travels along the line, not back"


def test_a_tap_means_the_closest_line(js):
    tap = """const c = make(); c.view = true; c.configure({});
        c.lines = new Map([[26, [[[0, 20], [100, 20]]]], [23, [[[0, 4], [50, 4]], [[50, 4], [100, 4]]]]]);
        c.map.found = %s.map((id) => ({ properties: { id } })); return c.at({ x: 50, y: 9 })"""
    assert js(tap % "[26, 23]") == 23
    assert js(tap % "[]") is None


def test_the_box_and_the_middle_of_a_corridor(js):
    lines = "[[[0, 1], [2, 3]], [[5, -1], [6, 0], [7, 4]]]"
    assert js(f"return boundsOf({lines})") == [[0, -1], [7, 4]]
    assert js(f"return middleOf({lines})") == [6, 0]


ONE = {"id": 32, "name": "Jamaica Av", "boroughs": "Queens", "place_in": "Queens", "from_to": "A to B", "ends": "ends read from the map, approximate",
       "status": "no project announced yet", "finished": None, "verdict": "faster", "why": "", "before": 6.07, "now": 6.41, "change": "+5.6%",
       "context": "+0.9%", "trips": 84096, "own": None}


def panel(js, **changes):
    return " | ".join(js(f"return make().panelNodes({json.dumps({**ONE, **changes})}).flat(9)"))


def test_the_panel_shows_the_change_next_to_the_other_streets(js):
    text = panel(js)
    for part in ("ends read from the map, approximate", "+5.6%", "6.1 mph", "6.4 mph", "Other streets in Queens", "+0.9%", "84,096", "doesn't show what caused"):
        assert part in text


def test_without_a_fair_comparison_the_panel_shows_no_numbers(js):
    text = panel(js, verdict="too early to tell", change=None, before=6.07, now=None, why="Fewer than 3 months.")
    assert "too early to tell" in text and "Fewer than 3 months." in text
    assert "%" not in text and "6.1" not in text


def test_our_own_speed_is_labelled_as_ours(js):
    text = panel(js, own={"mph": 5.0, "minutes": 40, "since": "2 PM"})
    assert "our own measurement | 5.0 mph |  since 2 PM" in text


def test_the_legend_has_the_colors_of_the_lines():
    css = (STATIC / "map" / "map.css").read_text(encoding="utf-8")
    colors = dict(re.findall(r'(faster|slower|"no clear change"): "(#\w{6})"', SCRIPT))
    assert len(colors) == 3
    for name, rule in (("faster", ".faster"), ("slower", ".slower"), ('"no clear change"', ".same")):
        assert f".corridor-key{rule} {{ background: {colors[name]}; }}" in css
    assert re.search(r'NO_NUMBER = "(#\w{6})"', SCRIPT)[1] in re.search(r"\.corridor-key \{[^}]*\}", css)[0]


def test_the_words_never_praise_blame_or_claim_a_cause():
    words = SCRIPT.lower()
    for claim in ("thanks to", "because of the", "success", "failed", "improved", "worse", "better"):
        assert claim not in words, claim


def test_on_a_phone_a_link_flies_to_the_strip_above_the_panel(js):
    """The panel is taller than half the screen: the corridor would end up behind it."""
    move = """
      globalThis.innerWidth = %d; globalThis.innerHeight = %d;
      const c = make(); c.panel.still = () => true;
      let asked; c.map.fitBounds = (bounds, options) => { asked = options; };
      c.move([[0, 0], [1, 1]], 45, %d); return asked;"""
    phone = js(move % (390, 844, 574))
    assert phone["padding"] == {"top": 75, "bottom": 586, "left": 24, "right": 24}
    assert js(move % (320, 480, 400))["padding"]["bottom"] == 480 - 75 - 120  # a small phone still keeps a strip
    wide = js(move % (1280, 800, 700))
    assert wide["padding"]["bottom"] == 60  # on a wide screen the panel is on the right


def test_a_link_looks_straight_down_on_a_phone_and_tilts_on_a_wide_screen(js):
    """Tilted, 28 of the 50 corridors slid behind the phone's panel."""
    follow_link = """
      globalThis.innerWidth = %d; globalThis.asked = [];
      const c = make();
      c.el = () => ({ replaceChildren() {} });
      c.panel = { still: () => true, open() { asked.push("panel"); }, covered: () => 500 };
      c.load = async () => {};
      c.pick = () => {};
      c.lines = new Map([[1, [[[0, 0], [1, 1]]]]]);
      c.info = new Map([[1, %s]]);
      c.move = (bounds, pitch, covered) => asked.push([pitch, covered]);
      c.open(1, { fly: true });
      return 0;"""
    for width, pitch in ((390, 0), (1280, 45)):
        js(follow_link % (width, json.dumps(ONE)))
        assert js("return asked") == ["panel", [pitch, 500]]  # the panel first: its height decides where the line goes
