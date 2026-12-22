"""The logic behind the event markers and the Tonight list (static/map/whatson.js), run in V8."""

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
NOW = 1797973200  # Tuesday 22 December 2026, 4 PM in New York
HOUR = 3600


@pytest.fixture(scope="module")
def js():
    source = "".join((MAP / name).read_text(encoding="utf-8") for name in ("fields.js", "whatson.js"))
    source = re.sub(r"^import .*$", "", source, flags=re.M).replace("export ", "")
    with py_mini_racer.MiniRacer() as ctx:
        # The test engine has no New York clock: this stand-in is for winter only (UTC-5).
        ctx.eval("""var Intl = { DateTimeFormat: function () { return { format: (d) => {
            const h = (d.getUTCHours() + 19) % 24, m = String(d.getUTCMinutes()).padStart(2, "0");
            return `${h % 12 || 12}:${m} ${h < 12 ? "AM" : "PM"}`; } }; } };""")
        ctx.eval(source)
        yield lambda code: json.loads(ctx.eval(f"JSON.stringify((() => {{ {code} }})())"))


def event(id="a", day="2026-12-22", start=NOW + 3 * HOUR, **more):
    values = {"id": id, "series": id, "title": id, "category": "culture", "borough": "Manhattan", "day": day, "start": start, "lat": 40.73, "lon": -73.99, "place": id}
    return {key: value for key, value in {**values, **more}.items() if value is not None}


def pick(js, events, **options):
    options = {"range": "all", "today": "2026-12-22", "lastDay": "2027-01-05", "now": NOW, **options}
    return [e["id"] for e in js(f"return pick({json.dumps(events)}, {json.dumps(options)})")]


@pytest.mark.parametrize(("choice", "today", "days"), [
    ("today", "2026-12-22", ["2026-12-22"]),
    ("tomorrow", "2026-12-31", ["2027-01-01"]),
    ("weekend", "2026-12-22", ["2026-12-26", "2026-12-27"]),
    ("weekend", "2026-12-26", ["2026-12-26", "2026-12-27"]),  # Saturday
    ("weekend", "2026-12-27", ["2026-12-27"]),  # Sunday: just today
    ("weekend", "2027-03-12", ["2027-03-13", "2027-03-14"]),  # the clocks change that Sunday
])
def test_the_date_switch(js, choice, today, days):
    assert js(f"return daysOf('{choice}', '{today}', '2027-01-05')") == days


def test_all_means_today_plus_fourteen_days(js):
    assert len(js("return daysOf('all', '2026-12-22', '2027-01-05')")) == 15


def test_filters_and_events_that_are_over(js):
    events = [event("on"), event("over", start=NOW - 3 * HOUR, end=NOW - HOUR), event("just-ended", start=NOW - 2 * HOUR, end=NOW - 600),
              event("no-end", start=NOW - 4 * HOUR), event("no-time", start=None), event("bronx", borough="Bronx", category="nature")]
    assert pick(js, events) == ["on", "just-ended", "no-time", "bronx"]
    assert pick(js, events, borough="Bronx") == ["bronx"]
    assert pick(js, events, category="nature", borough="Manhattan") == []


def test_a_repeating_event_is_listed_once(js):
    events = [event("one", series="s"), event("two", series="s", day="2026-12-23"), event("other")]
    assert [(e["id"], e["more"]) for e in js(f"return oncePerSeries({json.dumps(events)})")] == [("one", 1), ("other", 0)]
    # With only today chosen, it still tells you there are more days.
    assert js(f"return oncePerSeries({json.dumps(events[:1])}, {json.dumps(events)})")[0]["more"] == 1


def test_two_shows_on_one_day_are_both_told(js):
    # Found on the live site: a 6 PM and an 8:30 PM show, and only 6 PM was listed.
    shows = [event("early", series="s", start=NOW + 2 * HOUR), event("late", series="s", start=NOW + 4.5 * HOUR),
             event("next-day", series="s", day="2026-12-23", start=NOW + 26 * HOUR)]
    once = js(f"return oncePerSeries({json.dumps(shows)}).map((e) => [e.id, e.more, alsoText(e)])")
    assert once == [["early", 1, "also at 8:30 PM"]]
    three = [event(str(h), series="s", start=NOW + h * HOUR) for h in (1, 2, 4)]
    assert js(f"return oncePerSeries({json.dumps(three)}).map(alsoText)") == ["also at 6 PM and 8 PM"]
    # A last show, or one without a time, says nothing extra.
    assert js(f"return oncePerSeries({json.dumps([event('only'), event('no-time', start=None)])}).map(alsoText)") == ["", ""]


def test_tonight_comes_first_and_routine_classes_after(js):
    events = [event("morning", start=NOW - HOUR), event("zumba", tonight=True, quiet=True, start=NOW + HOUR), event("show", tonight=True)]
    assert [e["id"] for e in js(f"return {json.dumps(events)}.sort(byTime)")] == ["show", "zumba", "morning"]


def test_nearby_puts_events_without_a_place_last(js):
    events = [event("nowhere", lat=None, lon=None), event("far", lat=40.9), event("close", lat=40.731)]
    assert [e["id"] for e in js(f"return byDistance({json.dumps(events)}, [-73.99, 40.73])")] == ["close", "far", "nowhere"]


@pytest.mark.parametrize(("e", "text"), [
    (event(tonight=True, end=NOW + 5 * HOUR), "Tonight, 7 PM to 9 PM"),
    (event(start=NOW - HOUR, end=NOW + 1800), "On now, until 4:30 PM"),
    (event(day="2026-12-23", start=None), "Tomorrow, time not given"),
    (event(day="2027-01-02", start=NOW + 11 * 24 * HOUR), "Sat, Jan 2, 4 PM"),
])
def test_how_the_time_reads(js, e, text):
    assert js(f"return whenText({json.dumps(e)}, '2026-12-22', {NOW})") == text


@pytest.mark.parametrize(("events", "text"), [
    ([event(tonight=True, start=NOW + 4 * HOUR)], "TONIGHT 8 PM"),
    ([event(), event("b", tonight=True)], "TONIGHT ×2"),
    ([event(start=None)], "TODAY"),
    ([event(day="2026-12-26", start=NOW + 94 * HOUR)], "SAT 2 PM"),
])
def test_the_led_signs(js, events, text):
    assert js(f"return signText({json.dumps(events)}, '2026-12-22')") == text


def test_signs_hang_at_the_nearest_station(js):
    stations = [{"properties": {"id": i, "name": i}, "geometry": {"coordinates": at}} for i, at in (("A1", [-73.99, 40.735]), ("B2", [-73.95, 40.70]))]
    events = [event("one"), event("two"), event("far", lat=40.52, lon=-74.2), event("nowhere", lat=None, lon=None)]
    signs = js(f"return stationSigns({json.dumps(events)}, {json.dumps(stations)}, '2026-12-22')")
    assert [(s["name"], len(s["events"])) for s in signs] == [("A1", 2), ("far", 1)]
    assert signs[1]["point"] == [-74.2, 40.52]  # no station around: its own spot


def test_the_forecast_only_counts_inside_its_hours(js):
    areas = [{"lon": -73.97, "lat": 40.78, "stale": False, "hours": [{"start": NOW, "end": NOW + HOUR, "temp_f": 44}, {"start": NOW + 3 * HOUR, "end": NOW + 4 * HOUR, "temp_f": 41}]}]
    ask = lambda e: js(f"return forecastFor({json.dumps(e)}, {json.dumps(areas)}, {NOW + 60})")  # noqa: E731
    assert ask(event())["temp_f"] == 41
    assert ask(event(start=NOW - HOUR))["temp_f"] == 44  # already on: the weather now
    assert ask(event(start=NOW + 40 * HOUR)) is None and ask(event(start=None)) is None


def test_quiet_days_get_a_friendly_line(js):
    say = lambda count, **o: js(f"return quietNote({count}, {json.dumps({'range': 'today', 'filtered': False, **o})})")  # noqa: E731
    assert say(12) is None
    assert say(0, tomorrowCount=43) == "Nothing more today in the city's calendars. Tomorrow has 43."
    assert say(1).startswith("A quiet one: only 1 event today")
    assert say(0, filtered=True).startswith("Nothing matches") and say(2, filtered=True) is None


def test_the_next_train_per_direction(js):
    trains = [{"line": "6", "headsign": h, "minutes": m} for h, m in (("Pelham", 0), ("City Hall", 1), ("Pelham", 4))]
    assert [t["minutes"] for t in js(f"return nextPerDirection({json.dumps(trains)}, 4)")] == [0, 1]


def test_walking_estimates(js):
    assert js("return [0.01, 0.4, 1].map(walkMinutes)") == [1, 7, 16]
    assert js("return [1.609, 30].map(milesText)") == ["1.0 mi", "19 mi"]


def test_outside_text_is_never_put_in_as_html():
    """Titles, places and links come from outside: only textContent, never markup."""
    source = (MAP / "events.js").read_text(encoding="utf-8")
    assert not re.search(r"innerHTML|outerHTML|insertAdjacentHTML|document\.write|setHTML", source)
    assert 'startsWith("https://")' in source and 'rel: "noopener noreferrer"' in source
    assert not re.search(r"localStorage|fetch\(|sendBeacon", source)  # your location can't leave this file
