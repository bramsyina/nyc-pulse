"""GET /health for uptime monitoring."""

from datetime import timedelta

from nyc_pulse.web import create_app
from tests.conftest import FEED_TIME


def test_healthy_when_the_fetcher_is_running(loaded_session_factory, make_app):
    response = make_app(FEED_TIME + timedelta(seconds=30)).test_client().get("/health")
    assert response.status_code == 200
    assert response.json["status"] == "ok" and response.json["database"] == "ok"
    assert 0 < response.json["last_fetch_seconds_ago"] <= 60
    assert response.headers["Cache-Control"] == "no-store"


def test_stale_when_the_fetcher_stopped(loaded_session_factory, make_app):
    response = make_app(FEED_TIME + timedelta(minutes=10)).test_client().get("/health")
    assert response.status_code == 503 and response.json["status"] == "stale"


def test_stale_when_nothing_was_ever_fetched(make_app):
    response = make_app().test_client().get("/health")
    assert response.status_code == 503 and response.json["last_fetch_seconds_ago"] is None


def test_database_down_says_so_without_details(tmp_path):
    url = f"sqlite:///{(tmp_path / 'missing-folder' / 'x.db').as_posix()}"
    app = create_app(url, clock=lambda: FEED_TIME)
    response = app.test_client().get("/health")
    assert response.status_code == 503
    assert response.json == {"status": "error", "database": "unreachable", "last_fetch_seconds_ago": None}
    app.config["SESSION_FACTORY"].kw["bind"].dispose()
