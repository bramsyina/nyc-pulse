"""NYC Pulse as an installable app (a "Progressive Web App").

    /manifest.webmanifest   name, icons and colors: what a phone needs to put
                            NYC Pulse on its home screen and open it full screen
    /sw.js                  the service worker (service_worker/sw.js): keeps the app's
                            own files for quick starts, shows /offline without a
                            connection, and never stores live data
    /offline                the friendly page for when there's no connection
    /favicon.ico            the tab icon browsers ask for by themselves

A new deploy reaches users on their next open: the service worker's cache is
named after a fingerprint of every static file, so any change to them changes
sw.js, the browser installs the new worker, and that one drops the old cache.
"""

import hashlib
import json
from functools import lru_cache
from pathlib import Path

from flask import Blueprint, Response, current_app, render_template, send_from_directory, url_for

pwa = Blueprint("pwa", __name__)

WEB = Path(__file__).resolve().parent
STATIC = WEB / "static"
SW_SOURCE = WEB / "service_worker" / "sw.js"

# The app's own files, stored when the service worker installs. Map label
# glyphs (hundreds of small files) are kept as they're used instead.
PRECACHE_FOLDERS = ["map", "vendor", "fonts", "icons"]
PRECACHE_FILES = ["badges.css", "board.css", "board.js", "chart.js"]
SKIP_SUFFIXES = {".md", ".txt", ".py"}
SKIP_FOLDERS = {"glyphs"}

UNDERGROUND = "#050608"  # the underground world's night black: the app's splash and bars


def _static_files() -> list[Path]:
    files = [STATIC / name for name in PRECACHE_FILES]
    for folder in PRECACHE_FOLDERS:
        for path in sorted((STATIC / folder).rglob("*")):
            if path.is_file() and path.suffix not in SKIP_SUFFIXES and not SKIP_FOLDERS & set(path.relative_to(STATIC).parts):
                files.append(path)
    return [path for path in files if path.is_file()]


@lru_cache(maxsize=1)
def asset_version() -> str:
    """A fingerprint of every static file plus the worker and offline page:
    it changes whenever a deploy changes any of them."""
    digest = hashlib.sha256()
    for path in sorted(STATIC.rglob("*")) + [SW_SOURCE, WEB / "templates" / "offline.html"]:
        if path.is_file():
            digest.update(str(path.relative_to(WEB)).encode())
            digest.update(path.read_bytes())
    return digest.hexdigest()[:12]


def precache_urls() -> list[str]:
    urls = [url_for("pwa.offline"), url_for("pwa.manifest")]
    urls += [url_for("static", filename=path.relative_to(STATIC).as_posix()) for path in _static_files()]
    return urls


@pwa.get("/manifest.webmanifest")
def manifest():
    icon = lambda name: url_for("static", filename=f"icons/{name}")  # noqa: E731
    body = {
        "id": "/",
        "name": "NYC Pulse",
        "short_name": "NYC Pulse",
        "description": "How New York moves right now: live subway, Citi Bike and weather on a 3D map.",
        "start_url": "/",
        "scope": "/",
        "display": "standalone",
        "orientation": "any",
        # The underground world is the start; the map switches the bar color
        # to sky blue at street level (meta theme-color, see map/app.js).
        "background_color": UNDERGROUND,
        "theme_color": UNDERGROUND,
        "categories": ["travel", "navigation", "weather"],
        "icons": [
            {"src": icon("icon-192.png"), "sizes": "192x192", "type": "image/png", "purpose": "any"},
            {"src": icon("icon-512.png"), "sizes": "512x512", "type": "image/png", "purpose": "any"},
            {"src": icon("icon-maskable-512.png"), "sizes": "512x512", "type": "image/png", "purpose": "maskable"},
        ],
    }
    response = Response(json.dumps(body, indent=1), mimetype="application/manifest+json")
    response.cache_control.public = True
    response.cache_control.max_age = 3600
    return response


@pwa.get("/sw.js")
def service_worker():
    source = SW_SOURCE.read_text(encoding="utf-8")
    source = source.replace("__VERSION__", asset_version())
    source = source.replace("__PRECACHE__", json.dumps(precache_urls()))
    response = Response(source, mimetype="text/javascript")
    # Always check for a new worker: this is how a deploy reaches users.
    response.headers["Cache-Control"] = "no-cache"
    return response


@pwa.get("/offline")
def offline():
    response = current_app.make_response(render_template("offline.html"))
    response.headers["Cache-Control"] = "no-cache"
    return response


@pwa.get("/favicon.ico")
def favicon():
    return send_from_directory(STATIC / "icons", "favicon.ico", max_age=86400)
