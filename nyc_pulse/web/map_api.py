"""The map's data. Every time is POSIX seconds (UTC), so the browser can do math with it.

    GET /api/map/lines      the track between stations, one GeoJSON line per piece
                            of track and line color, plus our line badges
    GET /api/map/stations   one GeoJSON point per station, with its lines
    GET /api/map/trains     every running train: between which two stations,
                            and when it left the one and reaches the other

Lines and stations change once a week, so browsers and Cloudflare may keep
them for an hour (and check back cheaply with the ETag). Trains change all
the time: 10 seconds.
"""

import json
import threading
from datetime import datetime

from flask import Blueprint, current_app, jsonify, request
from sqlalchemy import select

from nyc_pulse.db import MapLayer
from nyc_pulse.lines import LINES, LINES_BY_ID
from nyc_pulse.web.context import db_session, iso, now
from nyc_pulse.web.map_used import note_map_used
from nyc_pulse.web.security import error_response
from nyc_pulse.web.trains import Routing, train_positions

map_api = Blueprint("map_api", __name__, url_prefix="/api/map")

SHAPES_MAX_AGE = 3600  # lines and stations
TRAINS_MAX_AGE = 10
TRAINS_REFRESH_SECONDS = 20  # how often the map asks for new train data
TRAINS_CACHE_SECONDS = 5  # one calculation serves everyone asking within 5 s

_lock = threading.Lock()


def _cache() -> dict:
    """Per-app memory for work that only changes now and then."""
    return current_app.extensions.setdefault("nyc_pulse_map", {})


def _layers(session) -> dict[str, MapLayer] | None:
    layers = {layer.name: layer for layer in session.scalars(select(MapLayer))}
    return layers if {"stations", "segments", "routing"} <= set(layers) else None


def _layer_stamp(session) -> datetime | None:
    return session.scalar(select(MapLayer.computed_at).where(MapLayer.name == "routing"))


def line_badges() -> dict:
    return {
        line.route_id: {"label": line.label, "name": line.name, "color": line.color, "text_color": line.text_color}
        for line in LINES
    }


def colored_segments(segments: dict) -> dict:
    """Split each piece of track into one feature per line color on it.

    Where lines of different colors share track (the A and the B on Central
    Park West), each color gets a "slot": -0.5 and 0.5 for two colors, so the
    map can draw them side by side instead of on top of each other.

    "ids" lists the lines with spaces around each (" A C E "), so a map filter
    can look for " G " without also matching the GS shuttle.
    """
    features = []
    for feature in segments["features"]:
        lines = [line for line in feature["properties"]["lines"] if line in LINES_BY_ID]
        colors = list(dict.fromkeys(LINES_BY_ID[line].color for line in lines))
        for slot, color in enumerate(colors):
            same_color = [line for line in lines if LINES_BY_ID[line].color == color]
            features.append({
                "type": "Feature",
                "geometry": feature["geometry"],
                "properties": {
                    "from": feature["properties"]["from"],
                    "to": feature["properties"]["to"],
                    "lines": same_color,
                    "ids": f" {' '.join(same_color)} ",
                    "color": color,
                    "slot": slot - (len(colors) - 1) / 2,
                },
            })
    return {"type": "FeatureCollection", "features": features}


def _shape_response(name: str):
    """Lines or stations: built once per weekly map refresh, then served from memory."""
    with db_session() as session:
        stamp = _layer_stamp(session)
        cache = _cache()
        if stamp is None:
            return error_response(503, "The map data isn't ready yet. Try again in a few minutes.")
        key = (name, stamp)
        if key not in cache:
            layers = _layers(session)
            if layers is None:
                return error_response(503, "The map data isn't ready yet. Try again in a few minutes.")
            if name == "lines":
                body = colored_segments(json.loads(layers["segments"].body))
                body["lines"] = line_badges()
            else:
                body = json.loads(layers["stations"].body)
            body["feed_version"] = layers["routing"].feed_version
            cache[key] = json.dumps(body, separators=(",", ":"))
    response = current_app.response_class(cache[key], mimetype="application/json")
    response.cache_control.public = True
    response.cache_control.max_age = SHAPES_MAX_AGE
    response.add_etag()
    return response.make_conditional(request)


@map_api.get("/lines")
def lines():
    return _shape_response("lines")


@map_api.get("/stations")
def stations():
    return _shape_response("stations")


def _routing(session, stamp) -> Routing | None:
    cache = _cache()
    if cache.get("routing_stamp") != stamp:
        layers = _layers(session)
        if layers is None:
            return None
        segments = json.loads(layers["segments"].body)
        keys = {(f["properties"]["from"], f["properties"]["to"]) for f in segments["features"]}
        cache["routing"] = Routing(json.loads(layers["routing"].body), keys)
        cache["routing_stamp"] = stamp
    return cache["routing"]


def _epoch(moment: datetime) -> int:
    return round(moment.timestamp())


@map_api.get("/trains")
def trains():
    moment = now()
    note_map_used(moment)  # every open map asks for trains, in both worlds
    cache = _cache()
    bucket = int(moment.timestamp() // TRAINS_CACHE_SECONDS)
    with _lock:  # one thread computes, the others wait a moment and reuse it
        if cache.get("trains_bucket") != bucket:
            with db_session() as session:
                stamp = _layer_stamp(session)
                routing = _routing(session, stamp) if stamp else None
                if routing is None:
                    return error_response(503, "The map data isn't ready yet. Try again in a few minutes.")
                positions = train_positions(session, moment, routing)
            cache["trains"] = {
                "generated_at": iso(moment),
                "now": _epoch(moment),
                "refresh_seconds": TRAINS_REFRESH_SECONDS,
                "fields": ["id", "line", "direction", "from", "to", "departs", "arrives"],
                "trains": [
                    [p.id, p.line, p.direction, p.from_station, p.to_station, _epoch(p.departs), _epoch(p.arrives)]
                    for p in positions
                ],
            }
            cache["trains_bucket"] = bucket
        body = cache["trains"]
    response = jsonify(body)
    response.cache_control.public = True
    response.cache_control.max_age = TRAINS_MAX_AGE
    return response
