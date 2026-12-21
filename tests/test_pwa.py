"""NYC Pulse as an installable app: manifest, icons, service worker, offline page.

The service worker itself runs here in V8 (like test_motion.py), with a stand-in
for the browser, so we test the real file: above all, that live data from
/api/ is never answered from a cache.
"""

import json
import os
import re
from pathlib import Path

import pytest
from PIL import Image

from nyc_pulse.web.pwa import asset_version

STATIC = Path(__file__).resolve().parents[1] / "nyc_pulse" / "web" / "static"

if os.environ.get("CI"):
    import py_mini_racer
else:
    py_mini_racer = pytest.importorskip("py_mini_racer", reason="pip install -r requirements-dev.txt")


@pytest.fixture
def client(make_app):
    return make_app().test_client()


def test_manifest_makes_an_installable_full_screen_app(client):
    response = client.get("/manifest.webmanifest")
    assert response.status_code == 200
    assert response.mimetype == "application/manifest+json"
    manifest = json.loads(response.get_data())
    assert manifest["name"] == "NYC Pulse"
    assert manifest["display"] == "standalone"
    assert manifest["start_url"] == "/" and manifest["scope"] == "/"
    assert manifest["theme_color"] and manifest["background_color"]
    purposes = {icon["purpose"] for icon in manifest["icons"]}
    assert purposes == {"any", "maskable"}
    for icon in manifest["icons"]:
        path = STATIC / icon["src"].removeprefix("/static/")
        width, height = (int(n) for n in icon["sizes"].split("x"))
        assert Image.open(path).size == (width, height), icon["src"]


def test_every_icon_exists_at_its_size():
    sizes = {"icon-192.png": 192, "icon-512.png": 512, "icon-maskable-512.png": 512, "apple-touch-icon.png": 180, "favicon-32.png": 32}
    for name, size in sizes.items():
        image = Image.open(STATIC / "icons" / name)
        assert image.size == (size, size), name
        assert image.mode == "RGB", f"{name} should have no see-through parts (iOS fills them black)"


def test_pages_link_the_manifest_and_the_apple_icon(client):
    for path in ("/", "/board", "/about"):
        page = client.get(path).get_data(as_text=True)
        assert 'rel="manifest" href="/manifest.webmanifest"' in page, path
        assert 'rel="apple-touch-icon"' in page, path
    page = client.get("/").get_data(as_text=True)
    assert 'name="apple-mobile-web-app-capable" content="yes"' in page
    assert "viewport-fit=cover" in page  # full screen on iPhone, around the notch


def test_installed_iphone_app_runs_edge_to_edge():
    css = (STATIC / "map" / "map.css").read_text(encoding="utf-8")
    js = (STATIC / "map" / "install.js").read_text(encoding="utf-8")
    # The map reaches the real bottom of the screen; controls stay in the safe area.
    assert ".map { position: fixed; inset: 0; bottom: calc(-1 * var(--screen-gap)); }" in css
    assert "--safe-bottom: max(0px, calc(env(safe-area-inset-bottom, 0px) - var(--screen-gap)));" in css
    assert "export function fitInstalledScreen()" in js


def test_install_hint_starts_hidden(client):
    page = client.get("/").get_data(as_text=True)
    assert re.search(r'<aside id="install-hint"[^>]*\bhidden\b', page)


def test_favicon(client):
    response = client.get("/favicon.ico")
    assert response.status_code == 200 and len(response.get_data()) > 100


def test_offline_page_is_friendly_and_shows_no_live_data(client):
    response = client.get("/offline")
    page = response.get_data(as_text=True)
    assert response.status_code == 200
    assert "You're offline" in page
    assert "<script" not in page


def test_csp_allows_the_manifest_everywhere_and_workers_only_on_the_map(client):
    for path in ("/", "/board", "/about", "/offline"):
        assert "manifest-src 'self'" in client.get(path).headers["Content-Security-Policy"], path
    assert "worker-src 'self'" in client.get("/").headers["Content-Security-Policy"]
    assert "worker-src" not in client.get("/board").headers["Content-Security-Policy"]
    # The service worker gets the strict policy: it never talks to the tile server.
    assert "tiles.openfreemap.org" not in client.get("/sw.js").headers["Content-Security-Policy"]


def test_service_worker_is_always_checked_for_updates(client):
    response = client.get("/sw.js")
    assert response.status_code == 200
    assert response.mimetype == "text/javascript"
    assert response.headers["Cache-Control"] == "no-cache"
    source = response.get_data(as_text=True)
    assert f'const VERSION = "{asset_version()}";' in source
    assert "__PRECACHE__" not in source and "__VERSION__" not in source


def test_the_version_is_a_fingerprint_of_our_files():
    assert re.fullmatch(r"[0-9a-f]{12}", asset_version())


def test_precache_holds_the_app_shell_but_no_live_data(client):
    source = client.get("/sw.js").get_data(as_text=True)
    urls = json.loads(re.search(r"const PRECACHE = (\[.*?\]);", source).group(1))
    assert "/offline" in urls and "/static/map/app.js" in urls and "/static/icons/icon-192.png" in urls
    assert any(url.endswith("maplibre-gl-worker.mjs") for url in urls)
    assert not any(url.startswith("/api/") or url == "/health" or url == "/" for url in urls)
    assert not any("/glyphs/" in url for url in urls)  # those are kept as they're used


# --- the service worker's own decisions, run in V8 ------------------------------------------

STUB = """
// Plain V8 has no browser URL class: a small stand-in with what the worker reads.
function URL(url, base) {
  const m = /^(https?:\\/\\/[^/]+)?(\\/[^?#]*)?/.exec(url);
  this.origin = m[1] || /^(https?:\\/\\/[^/]+)/.exec(base)[1];
  this.pathname = m[2] || "/";
  this.href = this.origin + this.pathname;
}
var handlers = {};
var self = {
  location: { origin: "https://nycpulse.dev" },
  addEventListener: (type, fn) => { handlers[type] = fn; },
  skipWaiting: () => Promise.resolve(),
  clients: { claim: () => Promise.resolve() },
};
var caches = {};
function decide(url, method, mode) {
  return strategyFor(new URL(url, "https://nycpulse.dev"), method || "GET", mode || "cors", self.location.origin);
}
function answered(url, mode) {
  let used = false;
  handlers.fetch({ request: { url: new URL(url, "https://nycpulse.dev").href, method: "GET", mode: mode || "cors" },
                   respondWith: () => { used = true; } });
  return used;
}
"""


@pytest.fixture(scope="module")
def sw(make_app_module):
    source = make_app_module.test_client().get("/sw.js").get_data(as_text=True)
    with py_mini_racer.MiniRacer() as ctx:
        ctx.eval(STUB + source)

        def run(code):
            return json.loads(ctx.eval(f"JSON.stringify((() => {{ {code} }})())"))

        yield run


@pytest.fixture(scope="module")
def make_app_module(tmp_path_factory):
    from nyc_pulse.web import create_app

    url = f"sqlite:///{(tmp_path_factory.mktemp('sw') / 'sw.db').as_posix()}"
    app = create_app(url)
    yield app
    app.config["SESSION_FACTORY"].kw["bind"].dispose()


@pytest.mark.parametrize("path", ["/api/bikes/status", "/api/weather/now", "/api/map/trains", "/api/lines", "/health"])
def test_live_data_always_goes_to_the_network_and_is_never_stored(sw, path):
    assert sw(f"return decide({json.dumps(path)})") == "network-only"
    # The worker doesn't step in at all, so nothing can come from or go into a cache.
    assert sw(f"return answered({json.dumps(path)})") is False


def test_pages_come_from_the_network_with_the_offline_page_as_fallback(sw):
    assert sw('return decide("/", "GET", "navigate")') == "page"
    assert sw('return decide("/board?station=127", "GET", "navigate")') == "page"
    assert sw('return answered("/", "navigate")') is True


def test_our_own_files_come_from_the_versioned_cache(sw):
    assert sw('return decide("/static/map/app.js")') == "app-file"
    assert sw('return decide("/manifest.webmanifest")') == "app-file"


def test_city_tiles_are_left_to_the_browser(sw):
    # Thousands of small files that never change: the browser's own cache handles
    # them (and cleans up when it's full), the app's cache would only grow.
    assert sw('return decide("/tiles/20260101-000000/15/9650/12320.pbf")') == "browser"


def test_other_sites_and_other_methods_are_left_to_the_browser(sw):
    assert sw('return decide("https://tiles.openfreemap.org/planet/1/2/3.pbf")') == "browser"
    assert sw('return decide("/static/map/app.js", "POST")') == "browser"
    assert sw('return answered("https://tiles.openfreemap.org/planet")') is False
