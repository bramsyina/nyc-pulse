"""The city tiles (buildings and trees) for the street-level map.

    GET /api/map/city                       which tile set is live, and its tile address
    GET /tiles/<version>/<z>/<x>/<y>.pbf    one tile, gzip-compressed

The tiles are built by nyc_pulse.city.build into CITY_TILES_DIR. Online,
Caddy serves /tiles/ straight from disk (deploy/Caddyfile) and this route is
only a fallback; locally it's how the tiles reach the browser.

A tile's address contains its version, so it never changes: browsers and
Cloudflare may keep it for a year. A tile with nothing in it (open water)
isn't on disk; it's answered with an empty tile instead of a 404, so the
browser's console stays clean.
"""

import json
import re
from pathlib import Path

from flask import Blueprint, Response, current_app, jsonify, send_file

from nyc_pulse.web.security import error_response

city_api = Blueprint("city_api", __name__)

VERSION = re.compile(r"^\d{8}-\d{6}$")
INFO_MAX_AGE = 300  # a new build reaches visitors within 5 minutes
TILE_MAX_AGE = 31_536_000  # a year: a tile's address never changes


def tiles_dir() -> Path:
    return Path(current_app.config["CITY_TILES_DIR"])


def live_info() -> dict | None:
    try:
        info = json.loads((tiles_dir() / "current.json").read_text())
    except (OSError, ValueError):
        return None
    return info if VERSION.match(str(info.get("version", ""))) else None


@city_api.get("/api/map/city")
def city():
    info = live_info()
    if info is None:
        return error_response(404, "The city tiles haven't been built yet")
    response = jsonify({
        "version": info["version"],
        "tiles": [f"/tiles/{info['version']}/{{z}}/{{x}}/{{y}}.pbf"],
        "minzoom": info["minzoom"],
        "maxzoom": info["maxzoom"],
        "bounds": info["bounds"],
    })
    response.cache_control.public = True
    response.cache_control.max_age = INFO_MAX_AGE
    return response


@city_api.get("/tiles/<version>/<int:z>/<int:x>/<int:y>.pbf")
def tile(version: str, z: int, x: int, y: int):
    if not VERSION.match(version) or not 0 <= z <= 22 or not (0 <= x < 2**z and 0 <= y < 2**z):
        return error_response(404, "Not found")
    folder = tiles_dir() / version
    if not folder.is_dir():
        return error_response(404, "Not found")
    path = folder / str(z) / str(x) / f"{y}.pbf"
    if path.is_file():
        response = send_file(path, mimetype="application/x-protobuf", conditional=True, max_age=TILE_MAX_AGE)
        response.headers["Content-Encoding"] = "gzip"
    else:
        response = Response(b"", mimetype="application/x-protobuf")
    response.cache_control.public = True
    response.cache_control.max_age = TILE_MAX_AGE
    response.cache_control.immutable = True
    return response
