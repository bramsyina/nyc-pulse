"""How mini trains move on the map (static/map/motion.js).

The browser code runs here in V8 (the mini-racer package), so these tests check
the real JavaScript, not a copy of it. The cases come from watching the live
map: fresh MTA data once a minute made trains leap ahead, and arrivals pushed
later (or the feed putting a train back a station) made them slide backwards.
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
FRAME = 1 / 60  # seconds per frame


@pytest.fixture(scope="module")
def js():
    source = (STATIC / "motion.js").read_text(encoding="utf-8")
    # Plain script instead of a module: drop "export" so the names become globals.
    source = source.replace("export const ", "const ").replace("export function ", "function ").replace("export class ", "class ")
    with py_mini_racer.MiniRacer() as ctx:
        ctx.eval(source)
        ctx.eval("var trains = {};")

        def run(code):
            return json.loads(ctx.eval(f"JSON.stringify((() => {{ {code} }})())"))

        yield run


def play(js, name, steps):
    """steps: list of ("update", leg, departs, arrives) or ("frames", t_from, t_to).
    Returns every drawn position as [leg, fraction, progress]."""
    return js(f"""
        const m = trains[{json.dumps(name)}] = new Motion();
        const out = [];
        for (const step of {json.dumps(steps)}) {{
          if (step[0] === "update") {{ m.update(step[1], step[2], step[3]); continue; }}
          for (let t = step[1]; t <= step[2] + 1e-9; t += {FRAME}) {{
            const at = m.advance(t, {FRAME});
            out.push(at ? [at.leg, at.fraction, m.shown] : null);
          }}
        }}
        return out;
    """)


def progress(positions):
    return [p[2] for p in positions]


def test_run_fraction_never_passes_the_next_station(js):
    # Leg ran from t=0 to t=100. Long after the predicted arrival, with no new
    # data saying it left, the train is still exactly at the next station.
    assert js("return [runFraction(0, 100, -5), runFraction(0, 100, 50), runFraction(0, 100, 100), runFraction(0, 100, 999)]") == [0, 0.5, 1, 1]


def test_first_sighting_is_placed_directly_at_its_estimate(js):
    # Halfway through its run on the very first frame: no glide from anywhere.
    positions = play(js, "first", [("update", "A05>A03", 0, 100), ("frames", 50, 50)])
    expected = js("return easeRun(0.5)")
    assert positions[0][0] == "A05>A03"
    assert positions[0][1] == pytest.approx(expected)


def test_waits_at_next_station_until_the_data_says_it_left(js):
    positions = play(js, "overdue", [("update", "A05>A03", 0, 100), ("frames", 90, 160)])
    assert all(p[0] == "A05>A03" and p[1] <= 1 for p in positions)
    assert positions[-1][1] == 1  # standing at A03, not beyond it


def test_never_moves_backwards_when_an_arrival_is_pushed_later(js):
    # Seen live on an N train: the arrival moved 43 s later, which moved the
    # estimated departure later too, so the estimate fell behind.
    positions = play(js, "slip", [
        ("update", "Q01>R31", 0, 645), ("frames", 470, 480),
        ("update", "Q01>R31", 28, 688), ("frames", 480, 520),
    ])
    shown = progress(positions)
    assert all(b >= a for a, b in zip(shown, shown[1:]))


def test_never_moves_backwards_when_the_feed_goes_back_a_station(js):
    # Seen live on an F train: D18>D17, then D17>D16, then D18>D17 again.
    positions = play(js, "flip", [
        ("update", "D18>D17", 0, 60), ("frames", 50, 70),
        ("update", "D17>D16", 75, 165), ("frames", 70, 95),
        ("update", "D18>D17", 0, 110), ("frames", 95, 130),
        ("update", "D17>D16", 75, 165), ("frames", 130, 140),
    ])
    shown = progress(positions)
    assert all(b >= a for a, b in zip(shown, shown[1:]))
    assert positions[-1][0] == "D17>D16"


def test_catches_up_at_a_believable_speed_with_fresh_data(js):
    # Waiting at A03 (old data), then fresh data says it left A03 73 s ago.
    # Legs here are 1000 m (the default track in motion.js).
    positions = play(js, "catch-up", [
        ("update", "A05>A03", -150, -30), ("frames", 0, 1),
        ("update", "A03>A02", -73, 28), ("frames", 1, 25),
    ])
    shown = progress(positions)
    meters_per_second = [(b - a) * 1000 / FRAME for a, b in zip(shown, shown[1:])]
    own_pace = 1.5 * 1000 / 101  # the train's own (eased) speed on this leg, at most
    assert max(meters_per_second) <= js("return CATCH_UP_METERS_PER_SECOND") + own_pace + 1
    assert min(meters_per_second) >= 0
    target = js("return trains['catch-up'].target(25)")
    assert shown[-1] == pytest.approx(target, abs=0.001)  # caught up, then on its estimate


def test_a_big_gap_still_closes_within_the_time_limit(js):
    # Fresh data puts the train 2.5 legs (2.5 km) ahead: hurry, but done in ~15 s.
    result = js("""
        const m = new Motion({ hasLeg: () => true, meters: () => 1000 });
        m.update("X1>X2", 0, 1000); m.advance(0, 1 / 60);
        m.update("X3>X4", 0, 1000);
        let t = 0; for (; t < 60 && m.target(t) - m.shown > 0.005; t += 1 / 60) m.advance(t, 1 / 60);
        return t;
    """)
    assert result <= js("return CATCH_UP_WITHIN_SECONDS") + 3


def test_a_train_heading_to_a_station_only_is_not_replaced_every_update(js):
    # Some trains come without a previous station. They sit at their next
    # station and must not fade out and in again on every refresh.
    result = js("""
        const m = new Motion();
        return [m.update(null, 0, 60, "D43"), m.update(null, 0, 70, "D43"), m.update(null, 0, 80, "D42")];
    """)
    assert result == [True, False, True]


def test_a_train_waiting_at_a_terminal_drives_off_without_a_jump(js):
    result = js("""
        const m = new Motion();
        m.update(null, 0, 0, "F01");
        const jump = m.update("F01>F02", 0, 100, "F02");
        const at = m.advance(30, 1 / 60);
        return [jump, at.leg, at.fraction];
    """)
    jump, leg, fraction = result
    assert (jump, leg) == (False, "F01>F02")
    assert fraction < 0.01  # starts where it stood, then catches up


def test_a_leg_the_data_skipped_is_driven_not_jumped(js):
    # Seen live on an N train: R06>R05, then straight to R04>R03 (it passed R04
    # between two updates). Track exists for R05>R04, so it drives that leg.
    result = js("""
        const m = new Motion({ hasLeg: (leg) => leg === "R05>R04", meters: () => 800 });
        const first = m.update("R06>R05", 0, 60);
        m.advance(70, 1 / 60);
        const skipped = m.update("R04>R03", 75, 160);
        const seen = new Set(), shown = [];
        for (let t = 80; t < 100; t += 1 / 60) { const at = m.advance(t, 1 / 60); seen.add(at.leg); shown.push(m.shown); }
        return [first, skipped, m.legs, [...seen], shown.every((v, i) => i === 0 || v >= shown[i - 1])];
    """)
    first, skipped, legs, seen, monotone = result
    assert (first, skipped) == (True, False)
    assert legs == ["R06>R05", "R05>R04", "R04>R03"]
    assert seen == ["R05>R04", "R04>R03"] and monotone


def test_unrelated_new_leg_jumps_instead_of_gliding_across_the_city(js):
    jumped = js("""
        const m = new Motion();
        const first = m.update("A05>A03", 0, 100);
        m.advance(50, 0.016);
        const unrelated = m.update("L08>L10", 40, 100);
        const at = m.advance(70, 0.016);
        return [first, unrelated, at.leg, at.fraction];
    """)
    assert jumped[:3] == [True, True, "L08>L10"]
    assert jumped[3] == pytest.approx(js("return easeRun(0.5)"))


def test_trains_layer_uses_the_tested_motion_code():
    trains_js = (STATIC / "trains.js").read_text(encoding="utf-8")
    assert 'import { Motion } from "./motion.js";' in trains_js
    assert "function easeRun" not in trains_js  # no second, untested copy
