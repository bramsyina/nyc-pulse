"""How buses move on the map (static/map/busmotion.js), run in V8: no jumping on the first
look, never backwards, never past the next stop, and old data fades."""

import json
import os
from pathlib import Path

import pytest

from nyc_pulse.buses.cells import cell
from nyc_pulse.buses.paths import Path as BusPath
from nyc_pulse.web.buses_api import _steps

if os.environ.get("CI"):
    import py_mini_racer  # in CI these tests must run, never skip
else:
    py_mini_racer = pytest.importorskip("py_mini_racer", reason="pip install -r requirements-dev.txt")

MAP = Path(__file__).resolve().parents[1] / "nyc_pulse" / "web" / "static" / "map"
FRAME = 1 / 60


@pytest.fixture(scope="module")
def js():
    source = (MAP / "busmotion.js").read_text(encoding="utf-8").replace("export ", "")
    with py_mini_racer.MiniRacer() as ctx:
        ctx.eval(source)
        yield lambda code: json.loads(ctx.eval(f"JSON.stringify((() => {{ {code} }})())"))


def drive(js, news, until):
    """news: [(moment it arrives, data)]. Returns [(time, meters)] for every frame from the first news on."""
    return js(f"""
      const news = {json.dumps(news)}, bus = new BusMotion(), track = [];
      for (let t = news[0][0]; t < {until}; t += {FRAME}) {{
        while (news.length && news[0][0] <= t) bus.update(news.shift()[1], t);
        track.push([t, bus.advance(t, {FRAME})]);
      }}
      return track;""")


def data(at, meters, speed=6.0, limit=10_000, trip=1):
    return {"trip": trip, "at": at, "meters": meters, "speed": speed, "limit": limit}


def moves(track):
    return [b[1] - a[1] for a, b in zip(track, track[1:])]


def test_the_first_look_puts_a_bus_where_it_is_now(js):
    track = drive(js, [(130, data(at=100, meters=500))], until=140)
    assert track[0][1] == pytest.approx(500 + 30 * 6, abs=1)  # its position was 30 seconds old
    assert max(moves(track)) < 0.2  # and from there it simply drives, no gliding in


def test_it_never_drives_backwards_and_never_leaps(js):
    news = [(30, data(0, 0, 8)), (60, data(30, 240, 2)), (90, data(60, 300, 0)), (120, data(90, 520, 7.5)), (150, data(120, 760, 8))]
    track = drive(js, news, until=200)
    assert min(moves(track)) >= 0
    assert max(moves(track)) <= 22 * FRAME


def test_a_fast_bus_is_not_sent_back(js):
    """On a highway a bus is 700 m further by the time we hear where it was."""
    news = [(at + 45, data(at, at * 16, 16)) for at in (0, 30, 60, 90)]
    assert min(moves(drive(js, news, until=160))) > 0


def test_it_waits_at_its_next_stop(js):
    track = drive(js, [(0, data(0, 100, speed=10, limit=350))], until=120)
    assert track[-1][1] <= 350
    assert track[-1][1] == pytest.approx(350, abs=2)


def test_we_stop_guessing_after_a_while(js):
    track = drive(js, [(0, data(0, 0, speed=5))], until=250)
    assert track[-1][1] <= 5 * 75


def test_far_behind_it_catches_up_within_seconds(js):
    track = drive(js, [(0, data(0, 0, 0)), (30, data(30, 600, 0))], until=70)
    assert min(moves(track)) >= 0
    assert next(t for t, m in track if m > 540) < 65


@pytest.mark.parametrize("new", [data(30, 1500), data(30, 40, trip=2)])
def test_much_too_far_or_another_trip_is_a_fresh_start(js, new):
    assert js(f"const b = new BusMotion(); b.update({json.dumps(data(0, 0, 0))}, 0); b.advance(0, 0); return b.update({json.dumps(new)}, 30);") is True
    assert js(f"const b = new BusMotion(); b.update({json.dumps(data(0, 0, 0))}, 0); b.advance(0, 0); return b.update({json.dumps(data(30, 150))}, 30);") is False


def test_an_older_answer_is_ignored(js):
    assert js(f"const b = new BusMotion(); b.update({json.dumps(data(60, 900))}, 60); b.advance(60, 0); b.update({json.dumps(data(30, 700))}, 61); return b.data.at;") == 60


def test_old_data_fades_and_disappears(js):
    assert js("return [0, 119, 210, 300, 900].map(solidity);") == [1, 1, 0.5, 0, 0]


def test_the_road_matches_the_server(js):
    """The browser unpacks what buses_api.py packs, and finds the same places on it."""
    coords = [(-73.95, 40.65), (-73.945, 40.65), (-73.945, 40.655), (-73.94, 40.655)]
    path = BusPath(coords, [], 2 * 0.005 * 84_340 + 0.005 * 110_540)
    piece = path.piece(100, 1100)
    places = js(f"const r = new Road({json.dumps(_steps(piece))}, 100, 1100); return [100, 400, 700, 1100].map((m) => r.at(m));")
    for meters, place in zip((100, 400, 700, 1100), places):
        assert place == pytest.approx(path.at(meters), abs=3e-5)
    assert js(f"const r = new Road({json.dumps(_steps(piece))}, 100, 1100); return r.heading(200);") == pytest.approx([1, 0], abs=0.01)
    assert js("return new Road([-7395000, 4065000], 5, 5).heading(5);") is None


def test_the_same_squares_as_the_server(js):
    for lon, lat in [(-73.99, 40.73), (-74.2, 40.51), (-73.71, 40.9)]:
        for zoom in (13, 14):
            assert tuple(js(f"return squareOf({lon}, {lat}, {zoom});")) == cell(lon, lat, zoom)
    assert len(js("return squaresFor([[-73.99, 40.73], [-73.99, 40.73], [-73.9, 40.73], [-73.8, 40.73]], 13, 2);")) == 2


def test_the_age_is_shown_after_a_minute(js):
    assert js("return [busAgeNote(null, false), busAgeNote(60, false), busAgeNote(75, false), busAgeNote(400, true)];") == [
        None, None, "BUSES 75 SEC BEHIND", "BUSES 7 MIN BEHIND · NOT LIVE"]
    assert js("return [ageText(22), ageText(89), ageText(150)];") == ["20 seconds old", "90 seconds old", "3 minutes old"]


def test_times_when_we_have_them_otherwise_stops(js):
    rows = [{"time": 1000 + 250}, {"time": 1010}, {"time": None, "stops_away": 0}, {"time": None, "stops_away": 1}, {"time": None, "stops_away": 4}, {"time": None}]
    assert js(f"return {json.dumps(rows)}.map((row) => whenAtStop(row, 1000));") == ["4 min", "now", "next stop", "1 stop away", "4 stops away", ""]


def test_a_third_stop_with_the_same_routes_is_skipped(js):
    stops = [{"id": i, "routes": r} for i, r in enumerate([["M1"], ["M1"], ["M1"], ["M2", "M3"], ["M4"]])]
    assert [s["id"] for s in js(f"return usefulStops({json.dumps(stops)});")] == [0, 1, 3]
