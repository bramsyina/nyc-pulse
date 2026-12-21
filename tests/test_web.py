from datetime import timedelta

from nyc_pulse.web import queries
from tests.conftest import FEED_TIME

TIMES_SQ = "127"


def test_line_statuses_count_running_trains(loaded_session_factory):
    with loaded_session_factory() as session:
        statuses = {s.line.route_id: s for s in queries.line_statuses(session, FEED_TIME)}

    assert statuses["1"].has_data and statuses["1"].running > 0
    assert statuses["3"].delayed == 1  # the one "Train delayed" alert
    assert statuses["W"].running == 0  # no W trains on a Saturday


def test_old_data_is_shown_as_no_data(loaded_session_factory):
    much_later = FEED_TIME + timedelta(minutes=10)
    with loaded_session_factory() as session:
        statuses = queries.line_statuses(session, much_later)
        arrivals = queries.next_arrivals(session, TIMES_SQ, much_later)

    assert not any(status.has_data for status in statuses)
    assert arrivals == []


def test_next_arrivals_are_upcoming_and_in_order(loaded_session_factory):
    with loaded_session_factory() as session:
        arrivals = queries.next_arrivals(session, TIMES_SQ, FEED_TIME)

    assert arrivals
    times = [a.arrival_time for a in arrivals]
    assert times == sorted(times)
    assert all(t >= FEED_TIME - queries.JUST_ARRIVED for t in times)
    assert {a.line.route_id for a in arrivals} <= {"1", "2", "3"}


def test_station_dropdown_sorts_numbers_naturally(loaded_session_factory):
    with loaded_session_factory() as session:
        names = [option.name for option in queries.stations_with_trains(session, FEED_TIME)]

    assert "Times Sq-42 St" in names
    assert names.index("14 St") < names.index("103 St")


def test_board_page_shows_new_york_time(make_app, loaded_session_factory):
    app = make_app()
    response = app.test_client().get(f"/board?station={TIMES_SQ}")
    page = response.get_data(as_text=True)

    assert response.status_code == 200
    assert "NYC PULSE" in page
    assert "9:00 AM" in page  # 14:00 UTC shown as New York time
    assert "2:00 PM" not in page  # never UTC on screen
    assert 'value="127" selected' in page
    assert "1 DLY" in page  # the delayed 3 train
    assert 'http-equiv="refresh" content="30"' in page


def test_board_page_works_with_an_empty_database(make_app):
    app = make_app()
    response = app.test_client().get("/board")

    assert response.status_code == 200
    assert "NO TRAINS EXPECTED" in response.get_data(as_text=True)


def test_about_page_credits_every_source_without_implying_affiliation(make_app):
    page = make_app().test_client().get("/about").get_data(as_text=True)
    assert "Citi Bike system data (Lyft), used under its" in page
    assert "Data Sharing Policy" in page
    assert "NOAA" in page and "National Weather Service" in page
    assert page.count("Not affiliated") >= 3
    assert "OpenStreetMap" in page and "SIL Open Font License" in page


def test_buildings_and_trees_are_credited_everywhere(make_app):
    from pathlib import Path

    client = make_app().test_client()
    credit_line = (Path(__file__).resolve().parents[1] / "nyc_pulse/web/static/map/city.js").read_text(encoding="utf-8")
    pages = {"map": client.get("/").get_data(as_text=True), "about": client.get("/about").get_data(as_text=True),
             "(i) on the map": credit_line}
    for where, text in pages.items():
        for source in ("NYC Open Data", "NYC Parks", "New Jersey", "OpenStreetMap"):
            assert source in text, f"{source} is missing in {where}"


def test_map_credits_name_the_bike_and_weather_sources(make_app):
    page = make_app().test_client().get("/").get_data(as_text=True)
    assert "Bike data: Citi Bike system data (Lyft), used under its Data Sharing Policy. Not affiliated." in page
    assert "Radar: NOAA MRMS · Forecast: National Weather Service. Not affiliated." in page
