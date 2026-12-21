"""The JSON API and the line page."""

from tests.conftest import ALERTS_TIME, FEED_TIME, save_alerts_fixture


def test_api_lines(make_app, loaded_session_factory):
    data = make_app().test_client().get("/api/lines").get_json()

    assert data["generated_at"] == "2026-12-19T14:00:20Z"
    assert len(data["lines"]) == 26
    one = next(line for line in data["lines"] if line["id"] == "1")
    assert one["trains_running"] > 0
    assert set(one["gap"]) == {"recent_median_seconds", "sample_size", "normal_seconds",
                               "normal_source", "ratio", "worse_than_usual"}
    assert next(line for line in data["lines"] if line["id"] == "3")["delayed_trips"] == 1


def test_api_lines_includes_active_alerts(make_app, loaded_session_factory):
    save_alerts_fixture(loaded_session_factory)
    data = make_app(ALERTS_TIME).test_client().get("/api/lines").get_json()
    two = next(line for line in data["lines"] if line["id"] == "2")
    assert [a["type"] for a in two["alerts"]] == ["Delays"]


def test_api_history(make_app, loaded_session_factory):
    client = make_app().test_client()
    data = client.get("/api/lines/A/history?hours=24").get_json()

    assert data["line"] == "A" and data["bucket_minutes"] == 15
    assert len(data["points"]) == 24 * 4 + 1
    assert set(data["points"][0]) == {"start", "median_gap_seconds", "normal_gap_seconds", "gaps_measured"}


def test_api_history_rejects_bad_input(make_app, database_url):
    client = make_app().test_client()
    assert client.get("/api/lines/XX/history").status_code == 404
    assert client.get("/api/lines/A/history?hours=0").status_code == 400
    response = client.get("/api/lines/A/history?hours=abc")
    assert response.status_code == 400 and "hours" in response.get_json()["error"]


def test_api_station_arrivals(make_app, loaded_session_factory):
    data = make_app().test_client().get("/api/stations/127/arrivals").get_json()
    assert data["station"] == {"id": "127", "name": "Times Sq-42 St"}
    assert data["arrivals"] and data["arrivals"][0]["arrival_time"].endswith("Z")


def test_api_alerts_filter_by_line(make_app, session_factory):
    save_alerts_fixture(session_factory)
    client = make_app(ALERTS_TIME).test_client()
    assert len(client.get("/api/alerts").get_json()["alerts"]) == 5
    only_two = client.get("/api/alerts?line=2").get_json()["alerts"]
    assert [a["id"] for a in only_two] == ["lmm:alert:281102:26"]


def test_line_page(make_app, loaded_session_factory):
    save_alerts_fixture(loaded_session_factory)
    client = make_app(ALERTS_TIME).test_client()
    page = client.get("/lines/2").get_data(as_text=True)

    assert "7 AV EXPRESS" in page
    assert "SERVICE ALERTS" in page and "signal problem at Church Av" in page
    assert "MINUTES BETWEEN TRAINS" in page
    assert client.get("/lines/XX").status_code == 404


def test_board_links_to_line_pages_and_shows_alerts(make_app, loaded_session_factory):
    save_alerts_fixture(loaded_session_factory)
    page = make_app(ALERTS_TIME).test_client().get("/board").get_data(as_text=True)
    assert 'href="/lines/A"' in page
    assert "SERVICE ALERTS" in page
