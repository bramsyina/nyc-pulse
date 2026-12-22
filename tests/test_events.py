"""What's on: reading each source, times, places, duplicates, cleanup and safe links."""

import json
import logging
from datetime import date, datetime, timedelta, timezone

import pytest
import requests
from sqlalchemy import select

from nyc_pulse.db import Event, EventPlace, SourceData
from nyc_pulse.events import parks, permits, places
from nyc_pulse.events.links import safe_link
from nyc_pulse.events.merge import merge
from nyc_pulse.events.model import EventItem, clean_text, new_york_time
from nyc_pulse.fetcher.events import from_json, refresh_events, to_json
from nyc_pulse.redact import RedactingFormatter
from nyc_pulse.web.rate_limit import RateLimiter
from tests.conftest import FIXTURES

NOW = datetime(2026, 12, 22, 21, 0, tzinfo=timezone.utc)  # 4 PM in New York


def rows(name: str) -> list[dict]:
    return json.loads((FIXTURES / "events" / f"{name}.json").read_text(encoding="utf-8"))


def square(lat, lon, size=0.001):
    ring = [[lon - size, lat - size], [lon + size, lat - size], [lon + size, lat + size], [lon - size, lat + size], [lon - size, lat - size]]
    return {"type": "MultiPolygon", "coordinates": [[ring]]}


def line(name, *points):
    return {"full_street_name": name, "the_geom": {"type": "MultiLineString", "coordinates": [[[lon, lat] for lat, lon in points]]}}


class FakeCity:
    """Stands in for NYC Open Data: serves the fixtures and a tiny street map."""

    def __init__(self):
        self.parks, self.permits = rows("parks"), rows("permits")
        self.requests = []
        self.areas = [
            {"cemsid": "4910", "name": "Great Lawn 02 Ditmars Blvd", "propertyname": "Astoria Park", "acres": "3", "multipolygon": square(40.7795, -73.9220)},
            {"cemsid": "11424", "name": "Orchard Beach Nature Center", "propertyname": "Pelham Bay Park", "acres": "1", "multipolygon": square(40.8705, -73.7870)},
            {"cemsid": "434", "name": "South Plaza", "propertyname": "Union Square Park", "acres": "1", "multipolygon": square(40.7352, -73.9908)},
            {"cemsid": "241", "name": "Father Duffy Square", "propertyname": "Father Duffy Square", "acres": "0.1", "multipolygon": square(40.7590, -73.9850)},
            {"cemsid": "3280", "name": "Flushing Meadows Corona Park", "propertyname": "Flushing Meadows Corona Park", "acres": "890", "multipolygon": square(40.74, -73.84, 0.01)},
            {"cemsid": "0", "name": "Somewhere else", "propertyname": "Somewhere else", "acres": "1", "multipolygon": square(40.7277, -73.9053)},
        ]
        self.streets = [
            line("CORTELYOU RD", (40.6400, -73.9670), (40.6406, -73.9650), (40.6410, -73.9640)),
            line("CORTELYOU RD", (40.6410, -73.9640), (40.6414, -73.9625)),
            line("RUGBY RD", (40.6380, -73.9665), (40.6400, -73.9670)),
            line("ARGYLE RD", (40.6390, -73.9635), (40.6410, -73.9640)),
            line("CARROLL ST", (40.6810, -73.9970), (40.6800, -73.9945)),
            line("COURT ST", (40.6810, -73.9970), (40.6820, -73.9960)),
            line("SMITH ST", (40.6800, -73.9945), (40.6815, -73.9935)),
            line("4 ST", (40.6722, -73.9838), (40.6728, -73.9850)),
            line("5 AVE", (40.6722, -73.9838), (40.6730, -73.9830)),
        ]

    def __call__(self, url, params):
        self.requests.append(url)
        if url == parks.URL:
            return self.parks
        if url == permits.URL:
            return self.permits
        if url == places.AREAS_URL:
            return self.areas
        if "within_circle" in params["$where"]:
            return [{"boroughcode": "4"}]
        return [row for row in self.streets if f"'{row['full_street_name']}'" in params["$where"]]


@pytest.fixture
def city():
    return FakeCity()


def stored(session_factory) -> dict[tuple[str, str], Event]:
    with session_factory() as session:
        return {(event.title, event.day): event for event in session.scalars(select(Event))}


def refresh(session_factory, city, now=NOW):
    with session_factory() as session:
        return refresh_events(session, now, city)


# --- reading each source ----------------------------------------------------------------------


def test_parks_events_keep_the_facts_and_the_official_link():
    items = {item.title: item for item in parks.parse(rows("parks"), NOW)}
    run = items["NYRR Open Run: Astoria Park"]
    assert (run.category, run.borough, run.quiet) == ("active", "Queens", False)
    assert run.starts_at == datetime(2026, 12, 26, 13, 45, tzinfo=timezone.utc)  # 8:45 AM in New York
    assert run.url.startswith("https://www.nycgovparks.org/events/2026/12/26/")  # http in the data
    assert items["Winter Lantern Festival"].category == "holiday"
    assert items["Birding: Owls"].category == "nature"
    yoga = items["Yoga en Español (Yoga in Spanish)"]  # "&#241;" in the data
    assert yoga.quiet and yoga.category == "active"
    assert not any("CANCELED" in title or "Virtual" in title for title in items)


@pytest.mark.parametrize(("text", "free"), [
    ("Join us for a free, year-round exercise program!", True), ("Admission is free.", True), ("This event is free and open to the public.", True),
    ("Feel free to bring a friend.", False), ("Free parking is available.", False), ("Free with museum admission.", False),
    ("The tour is free, but tickets cost $5.", False), ("A stress-free afternoon", False), ("", False),
])
def test_free_only_when_the_source_plainly_says_so(text, free):
    assert parks.says_free(text) is free


def test_permits_drop_routine_bookings_and_private_gatherings():
    kept = {(item.title, item.day.isoformat()) for item in permits.parse(rows("permits"), NOW)}
    assert kept == {
        ("NYRR Open Run at Astoria Park", "2026-12-26"), ("Birding: Owls", "2026-12-27"), ("Cortelyou Greenmarket Sunday", "2026-12-27"),
        ("Carroll Gardens Greenmarket Sunday", "2026-12-27"), ("Down to Earth Park Slope Farmers Market", "2027-01-03"),
        ("Union Square Holiday Market 2026", "2026-12-22"), ("NYE 2027", "2026-12-31"), ("Sri Chinmoy half marathon", "2027-01-01"),
    }


@pytest.mark.parametrize(("name", "kind", "routine"), [
    ("Lawn Closure - Harlem Meer", "Special Event", True), ("Soccer - Youth", "Sport - Youth", True), ("Wedding Ceremony", "Special Event", True),
    ("Street Health Outreach and Wellness", "Street Event", True), ("Jane Doe", "Special Event", True), ("Celebration", "Special Event", True),
    ("Afterschool Fun", "Open Street Partner Event", True), ("Summer Festival", "Special Event", False),
    ("Union Square Greenmarket", "Special Event", False), ("Good Riddance Day", "Plaza Partner Event", False),
])
def test_which_permits_are_routine(name, kind, routine):
    assert permits.is_routine(name, kind) is routine


def test_a_permit_that_runs_for_days_is_a_quiet_display():
    row = {"event_id": "1", "event_name": "Christmas Tree Lighting", "event_type": "Special Event", "event_borough": "Bronx", "event_location": "Poe Park: Plaza"}
    days = [{**row, "start_date_time": f"2026-12-{day}T00:00:00.000", "end_date_time": f"2026-12-{day}T23:00:00.000"} for day in range(22, 28)]
    assert all(item.quiet for item in permits.parse(days, NOW))
    assert not permits.parse(days[:1], NOW)[0].quiet


# --- times ------------------------------------------------------------------------------------


@pytest.mark.parametrize(("local", "utc"), [
    ("2026-12-22T19:30:00.000", "2026-12-23T00:30:00+00:00"),  # winter: 5 hours
    ("2027-07-04T19:30:00.000", "2027-07-04T23:30:00+00:00"),  # summer: 4 hours
    ("2027-03-14T02:30:00.000", "2027-03-14T07:30:00+00:00"),  # doesn't exist: the clock jumps to 3:30
    ("2027-11-07T01:30:00.000", "2027-11-07T05:30:00+00:00"),  # happens twice: the first one
])
def test_new_york_times_become_utc(local, utc):
    assert new_york_time(local).isoformat() == utc


@pytest.mark.parametrize("value", [None, "", "tonight", "2026-13-40T99:00"])
def test_a_broken_time_is_no_time(value):
    assert new_york_time(value) is None


def test_missing_times_are_left_open_not_invented():
    base = {"guid": "1", "title": "Open house", "location": "Somewhere", "coordinates": "40.7, -73.9"}
    no_end, midnight = parks.parse([{**base, "starttime": "2026-12-23T18:00:00.000"},
                                    {**base, "guid": "2", "starttime": "2026-12-23T00:00:00.000", "endtime": "2026-12-23T00:00:00.000"}], NOW)
    assert no_end.ends_at is None and no_end.starts_at is not None
    assert midnight.starts_at is None and midnight.day == date(2026, 12, 23)
    assert parks.parse([base], NOW) == []  # not even a day


def test_text_is_cleaned_to_one_plain_line():
    assert clean_text("  Caf&eacute;\n <b>night</b> &amp;amp; more\u202e ") == "Café night & more"
    assert len(clean_text("x" * 500)) == 160


# --- links ------------------------------------------------------------------------------------


@pytest.mark.parametrize("url", [
    "javascript:alert(1)", "https://evil.example/nyc.gov", "https://nyc.gov.evil.example/", "https://notnyc.gov/", "https://user@nyc.gov/",
    "https://nyc.gov:8443/", "//nyc.gov/x", "data:text/html,hi", "https://www.nyc.gov/\"onclick=", "https://nyc.gov\\@evil.example/", "", None, 5,
    "https://www.eventbrite.com/e/1", "https://nyc.gov/" + "x" * 500, "https://[broken/",
])
def test_unsafe_or_unknown_links_are_dropped(url):
    assert safe_link(url) is None


def test_official_links_become_https():
    assert safe_link("http://www.nycgovparks.org/events/1?a=b#top") == "https://www.nycgovparks.org/events/1?a=b"
    assert safe_link("https://www.nyc.gov/events") == "https://www.nyc.gov/events"


# --- places -----------------------------------------------------------------------------------


def test_events_land_on_the_right_block_or_nowhere(session_factory, city):
    refresh(session_factory, city)
    events = {title: event for (title, _), event in stored(session_factory).items()}
    cortelyou, carroll = events["Cortelyou Greenmarket Sunday"], events["Carroll Gardens Greenmarket Sunday"]
    assert (round(cortelyou.lat, 4), round(cortelyou.lon, 4)) == (40.6405, -73.9655)  # halfway the two corners
    assert (round(carroll.lat, 4), round(carroll.lon, 4)) == (40.6805, -73.9958)  # COURT STREET isn't "CT ST"
    slope = events["Down to Earth Park Slope Farmers Market"]  # area number "0" means none: use the street
    assert (round(slope.lat, 4), round(slope.lon, 4)) == (40.6722, -73.9838)
    assert events["Sri Chinmoy half marathon"].lat is None  # 890 acres: we don't know where


def test_an_area_number_for_another_park_is_not_trusted(city):
    wanted = {"k": ("Queens", ("434",), "Juniper Valley Park: Lawn")}  # 434 is Union Square
    assert places.find_places(wanted, city) == {"k": None}


def test_a_crossing_that_does_not_exist_gives_no_pin(city):
    wanted = {"k": ("Brooklyn", (), "CORTELYOU ROAD between RUGBY ROAD and SMITH STREET")}
    assert places.find_places(wanted, city) == {"k": None}


@pytest.mark.parametrize(("text", "name"), [
    ("EAST   63 STREET", "E 63 ST"), ("SEVENTH AVENUE", "7 AVE"), ("AVENUE OF THE AMERICAS", "AVE OF THE AMERICAS"), ("COURT STREET", "COURT ST"),
    ("MOUNT MORRIS PARK WEST", "MOUNT MORRIS PARK W"), ("Ft Washington Ave", "FORT WASHINGTON AVE"), ("BROADWAY", "BROADWAY"), ("W 42nd St", "W 42 ST"),
    ("O'BRIEN') OR 1=1", "O BRIEN OR 1 1"),  # nothing that could break out of the query
])
def test_street_names_are_written_like_the_citys_map(text, name):
    assert places.street_name(text) == name


def test_places_are_looked_up_only_once(session_factory, city):
    refresh(session_factory, city)
    city.requests.clear()
    refresh(session_factory, city, NOW + timedelta(hours=7))
    assert set(city.requests) == {parks.URL, permits.URL}


# --- the same event in two sources ------------------------------------------------------------


def item(source="parks", title="First Day Hike", hour=15, place="Hunter's Point South Park", **more):
    start = datetime(2026, 12, 26, hour, tzinfo=timezone.utc)
    values = dict(source=source, source_id=title + source, title=title, category="nature", day=date(2026, 12, 26), starts_at=start,
                  ends_at=None, place=place, borough="Queens", lat=40.74, lon=-73.96, permit_hours=source == "permits")
    return EventItem(**{**values, **more})


def test_the_same_event_from_two_sources_becomes_one(session_factory, city):
    refresh(session_factory, city)
    events = stored(session_factory)
    owls = events[("Birding: Owls", "2026-12-27")]
    assert owls.sources == "parks,permits" and not owls.permit_hours and owls.url
    assert events[("NYRR Open Run: Astoria Park", "2026-12-26")].sources == "parks,permits"
    assert ("NYRR Open Run at Astoria Park", "2026-12-26") not in events


@pytest.mark.parametrize(("a", "b", "count"), [
    (item(), item("permits", "FIRST DAY HIKE", 13), 1),
    (item(), item("permits", "First Day Hike", lat=40.90), 2),  # 18 km apart
    (item(), item("permits", "First Day Hike", day=date(2026, 12, 27)), 2),
    (item(title="Yoga", hour=15), item(title="Yoga", hour=18, source_id="later"), 2),  # two classes on one day
    (item("permits", "Carroll Greenmarket Sunday", lat=None, lon=None, place="Carroll Street"),
     item("permits", "Cortelyou Greenmarket Sunday", lat=None, lon=None, place="Cortelyou Road"), 2),
])
def test_what_counts_as_the_same_event(a, b, count):
    assert len(merge([[a], [b]])) == count


# --- changes, cleanup and failures ------------------------------------------------------------


def test_cancelled_events_disappear_and_moved_ones_move(session_factory, city):
    refresh(session_factory, city)
    owls = next(row for row in city.parks if row["title"] == "Birding: Owls")
    owls["starttime"], owls["endtime"] = "2026-12-28T15:00:00.000", "2026-12-28T16:00:00.000"
    next(row for row in city.parks if row["title"] == "Winter Lantern Festival")["title"] = "CANCELED: Winter Lantern Festival"
    city.permits = [row for row in city.permits if row["event_name"] != "Birding: Owls"]
    refresh(session_factory, city, NOW + timedelta(hours=7))
    events = stored(session_factory)
    assert events[("Birding: Owls", "2026-12-28")].starts_at == datetime(2026, 12, 28, 20, tzinfo=timezone.utc)
    assert ("Birding: Owls", "2026-12-27") not in events
    assert not any("Lantern" in title for title, _ in events)


def test_events_are_deleted_soon_after_they_end(session_factory, city):
    refresh(session_factory, city)
    key = ("Winter Lantern Festival", "2026-12-22")  # until 10 PM: 3:00 UTC
    refresh(session_factory, city, datetime(2026, 12, 23, 2, 55, tzinfo=timezone.utc))
    assert key in stored(session_factory)
    refresh(session_factory, city, datetime(2026, 12, 23, 3, 31, tzinfo=timezone.utc))
    assert key not in stored(session_factory)


def test_when_a_source_is_down_its_last_list_stays(session_factory, city, caplog):
    refresh(session_factory, city)
    before = len(stored(session_factory))

    def broken(url, params):
        if url == parks.URL:
            raise requests.ConnectionError(f"{url}?apikey=TOP-SECRET-123")
        return city(url, params)

    with session_factory() as session:
        note = refresh_events(session, NOW + timedelta(hours=7), broken)
    assert "parks failed" in note and len(stored(session_factory)) >= before - 1
    assert "ConnectionError" in caplog.text and "TOP-SECRET-123" not in caplog.text + note


def test_each_source_is_read_a_few_times_a_day_at_most(session_factory, city):
    for half_hours in range(48):
        refresh(session_factory, city, NOW + timedelta(minutes=30 * half_hours))
    assert city.requests.count(parks.URL) == city.requests.count(permits.URL) == 4


def test_a_stored_list_reads_back_the_same():
    items = parks.parse(rows("parks"), NOW) + permits.parse(rows("permits"), NOW)
    assert from_json(to_json(items)) == items


# --- keys never leak --------------------------------------------------------------------------


def test_log_lines_never_show_a_key(monkeypatch):
    monkeypatch.setenv("NYC_EVENTS_API_KEY", "abc123secret")
    try:
        raise requests.HTTPError("403 for https://api.example/search?apikey=abc123secret")
    except requests.HTTPError as error:
        record = logging.LogRecord("x", logging.WARNING, "f", 1, "job failed: %s", (error,), (type(error), error, error.__traceback__))
    line = RedactingFormatter("%(message)s").format(record)
    assert "abc123secret" not in line and "[hidden]" in line and "Traceback" in line


# --- the API ---------------------------------------------------------------------------------


def test_the_api_lists_events_and_leaves_out_what_is_unknown(session_factory, make_app, city, monkeypatch):
    monkeypatch.setenv("NYC_EVENTS_API_KEY", "abc123secret")
    refresh(session_factory, city)
    response = make_app(NOW).test_client().get("/api/events")
    body = response.get_json()
    events = {(event["title"], event["day"]): event for event in body["events"]}
    lantern = events[("Winter Lantern Festival", "2026-12-22")]
    assert lantern["tonight"] and lantern["start"] == 1797976800 and lantern["borough"] == "Queens"
    assert "free" not in lantern  # the source doesn't say
    marathon = events[("Sri Chinmoy half marathon", "2027-01-01")]
    assert "lat" not in marathon and "url" not in marathon and "tonight" not in marathon
    assert (body["today"], body["last_day"], body["stale"]) == ("2026-12-22", "2027-01-05", False)
    assert response.headers["Cache-Control"] == "public, max-age=300"
    assert "abc123secret" not in response.get_data(as_text=True)


def test_a_bad_link_in_the_database_still_never_gets_out(session_factory, make_app, city):
    refresh(session_factory, city)
    with session_factory() as session:
        for event in session.scalars(select(Event)):
            event.url = "javascript:alert(1)"
        session.commit()
    assert "javascript" not in make_app(NOW).test_client().get("/api/events").get_data(as_text=True)


def test_before_the_first_fetch_the_api_says_so(make_app):
    assert make_app(NOW).test_client().get("/api/events").status_code == 503


def test_events_count_toward_the_rate_limit(session_factory, make_app, city):
    refresh(session_factory, city)
    app = make_app(NOW)
    app.config["RATE_LIMITERS"]["api"] = RateLimiter(limit=2)
    client = app.test_client()
    assert [client.get("/api/events").status_code for _ in range(3)] == [200, 200, 429]


def test_old_places_are_forgotten(session_factory, city):
    refresh(session_factory, city)
    with session_factory() as session:
        assert session.scalars(select(EventPlace)).first() is not None
        assert json.loads(session.get(SourceData, "events:parks").body)
    refresh(session_factory, city, NOW + timedelta(days=130))
    with session_factory() as session:
        assert all(place.checked_at > NOW for place in session.scalars(select(EventPlace)))
