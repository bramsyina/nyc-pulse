"""Security headers, rate limits, the visitor's IP, input checks and safe errors."""

import re
from pathlib import Path

import pytest
from werkzeug.datastructures import Headers

from nyc_pulse.web.client_ip import client_ip, parse_networks
from nyc_pulse.web.rate_limit import RateLimiter

PROXY = parse_networks(["172.16.0.0/12"])
CLOUDFLARE_PEER = "104.16.0.1"  # inside Cloudflare's 104.16.0.0/13


@pytest.fixture
def client(make_app):
    return make_app().test_client()


@pytest.mark.parametrize("path", ["/", "/board", "/lines/A", "/api/lines", "/health", "/static/board.css", "/does-not-exist"])
def test_every_response_has_security_headers(client, path):
    headers = client.get(path).headers
    assert headers["Strict-Transport-Security"].startswith("max-age=")
    assert headers["X-Content-Type-Options"] == "nosniff"
    assert headers["X-Frame-Options"] == "DENY"
    assert headers["Referrer-Policy"] == "strict-origin-when-cross-origin"
    assert "camera=()" in headers["Permissions-Policy"]
    csp = headers["Content-Security-Policy"]
    assert "default-src 'none'" in csp and "frame-ancestors 'none'" in csp
    assert "unsafe-inline" not in csp and "unsafe-eval" not in csp


def test_pages_need_no_inline_code(loaded_session_factory, make_app):
    client = make_app().test_client()
    for path in ["/", "/board", "/lines/A"]:
        html = client.get(path).get_data(as_text=True)
        assert not re.search(r"\sstyle=", html), path  # would be blocked by our CSP
        assert not re.search(r"\son[a-z]+=", html), path  # onclick= and friends, too
        assert not re.search(r"<script>", html), path  # only <script src=...> and JSON data


def csp_rules(response) -> dict[str, str]:
    rules = [rule.strip().split(" ", 1) for rule in response.headers["Content-Security-Policy"].split(";")]
    return {name: value for name, value in rules}


def test_only_the_map_may_fetch_tiles_and_start_a_worker(client):
    """The map page (and MapLibre's worker, which fetches the tiles) may reach
    exactly one outside host; every other response keeps the strict policy."""
    for path in ["/", "/static/vendor/maplibre-gl-6.23.0/maplibre-gl-worker.mjs"]:
        rules = csp_rules(client.get(path))
        assert rules["connect-src"] == "'self' https://tiles.openfreemap.org", path
        assert rules["worker-src"] == "'self'", path
        assert rules["script-src"] == "'self'" and rules["img-src"] == "'self'", path
        assert "blob:" not in str(rules) and "*" not in str(rules), path
    for path in ["/board", "/lines/A", "/api/map/trains", "/static/map/app.js"]:
        rules = csp_rules(client.get(path))
        assert rules["connect-src"] == "'self'", path
        assert "worker-src" not in rules, path


def test_map_page_loads_our_own_maplibre(client):
    html = client.get("/").get_data(as_text=True)
    assert '<script type="module" src="/static/map/app.js' in html
    assert "/static/vendor/maplibre-gl-6.23.0/maplibre-gl.css" in html
    assert 'href="/board' in html  # the departure board is one click away
    assert "estimates" in html  # train positions are labeled as estimates
    js = client.get("/static/vendor/maplibre-gl-6.23.0/maplibre-gl.mjs")
    assert js.status_code == 200 and js.mimetype == "text/javascript"  # modules need a JavaScript type


def test_old_board_links_still_work(client):
    response = client.get("/?station=127")
    assert response.status_code == 302 and response.headers["Location"].endswith("/board?station=127")


def test_style_block_nonce_matches_the_header(session_factory, make_app):
    from tests.test_gaps import NOW, add_gaps  # a line page with a chart has a <style> block

    with session_factory() as session:
        add_gaps(session, "A", 8, 300)
        session.commit()
    response = make_app(NOW).test_client().get("/lines/A")
    assert "<svg" in response.get_data(as_text=True)
    nonce = re.search(r"'nonce-([^']+)'", response.headers["Content-Security-Policy"]).group(1)
    assert f'<style nonce="{nonce}">' in response.get_data(as_text=True)
    # A new nonce for every request.
    again = make_app(NOW).test_client().get("/lines/A").headers["Content-Security-Policy"]
    assert nonce not in again


def test_badge_colors_come_from_a_stylesheet(client):
    response = client.get("/line-colors.css")
    assert response.mimetype == "text/css"
    assert ".line-A { background: " in response.get_data(as_text=True)


# --- rate limits -----------------------------------------------------------

def test_rate_limiter_counts_per_visitor_and_window():
    clock = [0.0]
    limiter = RateLimiter(limit=2, window_seconds=60, clock=lambda: clock[0])
    assert limiter.hit("a") is None and limiter.hit("a") is None
    assert limiter.hit("a") == 60  # third request in the same minute
    assert limiter.hit("b") is None  # someone else is fine
    clock[0] = 61.0
    assert limiter.hit("a") is None  # a new minute


def test_api_answers_429_when_over_the_limit(make_app):
    app = make_app()
    app.config["RATE_LIMITERS"]["api"] = RateLimiter(limit=2)
    client = app.test_client()
    assert [client.get("/api/alerts").status_code for _ in range(3)] == [200, 200, 429]
    response = client.get("/api/alerts")
    assert response.json == {"error": "Too many requests. Please slow down."}
    assert int(response.headers["Retry-After"]) >= 1
    # Static files aren't counted; pages have their own budget.
    assert client.get("/static/board.css").status_code == 200
    assert client.get("/health").status_code in (200, 503)


def test_visitors_behind_cloudflare_are_counted_separately(make_app, monkeypatch):
    monkeypatch.setenv("TRUSTED_PROXIES", "127.0.0.0/8")
    app = make_app()
    app.config["RATE_LIMITERS"]["api"] = RateLimiter(limit=1)
    client = app.test_client()

    def get(visitor):
        return client.get("/api/alerts", headers={"X-Real-IP": CLOUDFLARE_PEER, "CF-Connecting-IP": visitor}).status_code

    assert get("203.0.113.1") == 200
    assert get("203.0.113.2") == 200  # a different visitor, not the same "Caddy" address
    assert get("203.0.113.1") == 429


# --- the visitor's IP ------------------------------------------------------

def test_cloudflare_header_is_used_only_from_cloudflare():
    headers = Headers({"X-Real-IP": CLOUDFLARE_PEER, "CF-Connecting-IP": "203.0.113.7"})
    assert client_ip("172.18.0.1", headers, PROXY) == "203.0.113.7"


def test_a_faked_cloudflare_header_is_ignored():
    # Someone connects straight to the server (not through Cloudflare) and
    # claims to be someone else: Caddy reports their real address, we use it.
    headers = Headers({"X-Real-IP": "198.51.100.9", "CF-Connecting-IP": "203.0.113.7"})
    assert client_ip("172.18.0.1", headers, PROXY) == "198.51.100.9"


def test_forwarding_headers_from_strangers_are_ignored():
    headers = Headers({"X-Real-IP": CLOUDFLARE_PEER, "CF-Connecting-IP": "203.0.113.7"})
    assert client_ip("198.51.100.9", headers, PROXY) == "198.51.100.9"  # not our proxy
    assert client_ip("127.0.0.1", headers, []) == "127.0.0.1"  # no trusted proxies (own PC)


def test_garbage_addresses_are_ignored():
    headers = Headers({"X-Real-IP": CLOUDFLARE_PEER, "CF-Connecting-IP": "not-an-ip, 1.2.3.4"})
    assert client_ip("172.18.0.1", headers, PROXY) == CLOUDFLARE_PEER
    assert client_ip("172.18.0.1", Headers({"X-Real-IP": "x" * 500}), PROXY) == "172.18.0.1"
    assert client_ip(None, Headers(), PROXY) == "unknown"


# --- input checks and errors -----------------------------------------------

@pytest.mark.parametrize("hours", ["abc", "0", "-5", "169", "99999999999999999999", "1.5", ""])
def test_bad_hours_are_refused(client, hours):
    response = client.get(f"/api/lines/A/history?hours={hours}")
    assert response.status_code == 400
    assert response.json == {"error": "hours must be a whole number from 1 to 168"}


@pytest.mark.parametrize("path", ["/api/stations/NOPE/arrivals", "/api/stations/1271271271/arrivals",
                                  "/api/lines/XYZ/history", "/api/nothing"])
def test_unknown_things_give_a_short_json_404(client, path):
    response = client.get(path)
    assert response.status_code == 404
    assert response.json == {"error": "Not found"}


def test_alerts_line_filter_is_checked(client):
    response = client.get("/api/alerts?line=<script>")
    assert response.status_code == 400 and "<script>" not in response.get_data(as_text=True)


def test_unknown_station_on_the_board_falls_back_to_the_default(client):
    response = client.get("/board?station=%3Cb%3Ehi")
    assert response.status_code == 200
    assert "<b>hi" not in response.get_data(as_text=True)


def test_wrong_method_is_refused(client):
    response = client.post("/api/lines")
    assert response.status_code == 405 and response.json == {"error": "Method not allowed"}


def test_crashes_show_no_details(make_app):
    app = make_app()

    @app.get("/api/boom")
    def boom():
        raise RuntimeError("secret internal detail: password=hunter2")

    response = app.test_client().get("/api/boom")
    assert response.status_code == 500
    assert response.json == {"error": "Something went wrong on our side."}

    html = app.test_client().get("/lines/NOPE").get_data(as_text=True)
    assert "Traceback" not in html and "NOT FOUND" in html


def test_protobuf_uses_the_compiled_parser():
    # SECURITY.md relies on this: the two protobuf advisories we accept only
    # affect the pure-Python parser.
    from google.protobuf.internal import api_implementation

    assert api_implementation.Type() == "upb"


def test_only_the_map_page_may_ask_for_a_location(client):
    assert "geolocation=(self)" in client.get("/").headers["Permissions-Policy"]
    for path in ["/board", "/lines/A", "/about", "/api/lines"]:
        assert "geolocation=()" in client.get(path).headers["Permissions-Policy"], path


def test_we_never_use_imagemath():
    # SECURITY.md accepts Pillow advisory GHSA-rr9w-vmjp-9cg9 because of this.
    root = Path(__file__).resolve().parents[1]
    for folder in ("nyc_pulse", "scripts"):
        for file in (root / folder).rglob("*.py"):
            assert "ImageMath" not in file.read_text(encoding="utf-8"), file
