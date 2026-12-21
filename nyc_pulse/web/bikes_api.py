"""Citi Bike for our map: the backend of the street-level bike layer.

    GET /api/bikes/stations        every station: name, place, docks, and the outlines
                                   of our hexagon areas (changes rarely)
    GET /api/bikes/status          what every station and every area has now
    GET /api/bikes/stations/<id>   one station for its panel, with "usual for this hour"

This is not a public data service. Citi Bike's Data Sharing Policy doesn't
allow re-hosting its data as a stand-alone dataset, so: only "now" goes out,
in compact arrays shaped for our map; there is no history or bulk export;
the history tables stay on the server; search engines are asked not to index
it; and the README doesn't document it as an API.
"""

import hashlib
import json
import re
import threading
from datetime import timedelta

from flask import Blueprint, current_app, jsonify, request
from sqlalchemy import func, select

from nyc_pulse import thresholds
from nyc_pulse.areas import area_outline
from nyc_pulse.db import BikeHourly, BikeStation, BikeStatus, SourceData
from nyc_pulse.fetcher.bikes import station_state
from nyc_pulse.timeutil import floor_hour, hour_of_week
from nyc_pulse.web.context import db_session, iso, now
from nyc_pulse.web.security import error_response

bikes_api = Blueprint("bikes_api", __name__, url_prefix="/api/bikes")

STATIONS_MAX_AGE = 3600
STATUS_MAX_AGE = 30  # the feed itself changes once a minute
STATUS_REFRESH_SECONDS = 60  # how often the map asks
STATUS_CACHE_SECONDS = 10  # one calculation serves everyone asking within 10 s
STATION_ID = re.compile(r"[A-Za-z0-9_.-]{1,64}")
NOT_READY = "The bike data isn't ready yet. Try again in a few minutes."

_lock = threading.Lock()


def _cache() -> dict:
    return current_app.extensions.setdefault("nyc_pulse_bikes", {})


def _private(response):
    """Our map's backend, not a public dataset: keep it out of search engines."""
    response.headers["X-Robots-Tag"] = "noindex"
    return response


def _stations(session) -> tuple[str, list[BikeStation]]:
    """All stations in a fixed order, and a short version string that changes
    whenever the list does (the status rows line up with this order)."""
    stations = list(session.scalars(select(BikeStation).order_by(BikeStation.station_id)))
    fingerprint = hashlib.sha1("|".join(f"{s.station_id}:{s.capacity}:{s.lat}:{s.lon}" for s in stations).encode())
    return fingerprint.hexdigest()[:12], stations


@bikes_api.get("/stations")
def stations():
    with db_session() as session:
        version, rows = _stations(session)
    if not rows:
        return error_response(503, NOT_READY)
    cache = _cache()
    if cache.get("stations_version") != version:
        body = {
            "version": version,
            "fields": ["id", "name", "lon", "lat", "capacity", "region"],
            "stations": [[s.station_id, s.name, round(s.lon, 5), round(s.lat, 5), s.capacity, s.region] for s in rows],
            # Outlines once here (cached for an hour), so /status only says how each area is doing.
            "areas": {area: area_outline(area) for area in sorted({s.area for s in rows})},
        }
        cache["stations"] = json.dumps(body, separators=(",", ":"))
        cache["stations_version"] = version
    response = current_app.response_class(cache["stations"], mimetype="application/json")
    response.cache_control.public = True
    response.cache_control.max_age = STATIONS_MAX_AGE
    response.add_etag()
    return _private(response.make_conditional(request))


def area_level(stations: int, bikes: int, empty: int) -> str:
    """How an area is doing, counting only stations in service:
    "dry" when half of them are empty or there's less than a bike per station,
    "low" under three bikes per station, else "good"."""
    if empty * 2 >= stations or bikes < stations:
        return "dry"
    if bikes < 3 * stations:
        return "low"
    return "good"


def build_areas(rows: list[tuple[BikeStation, BikeStatus]]) -> list[list]:
    """[area, stations, bikes, ebikes, empty, level] for every hexagon with at
    least one station in service. Closed stations are left out completely, so
    a closed station never makes an area look dry."""
    totals = {}
    for station, status in rows:
        if not status.in_service:
            continue
        area = totals.setdefault(station.area, {"stations": 0, "bikes": 0, "ebikes": 0, "empty": 0})
        area["stations"] += 1
        area["bikes"] += status.bikes
        area["ebikes"] += status.ebikes
        area["empty"] += status.bikes == 0
    return [
        [area, c["stations"], c["bikes"], c["ebikes"], c["empty"], area_level(c["stations"], c["bikes"], c["empty"])]
        for area, c in sorted(totals.items())
    ]


def data_age(moment, data_time) -> dict:
    """How old the data is, and whether that's too old to call it live."""
    age = round((moment - data_time).total_seconds()) if data_time else None
    return {
        "data_time": round(data_time.timestamp()) if data_time else None,
        "age_seconds": age,
        "stale": age is None or age > thresholds.STALE_AFTER.total_seconds(),
    }


@bikes_api.get("/status")
def status():
    moment = now()
    cache = _cache()
    bucket = int(moment.timestamp() // STATUS_CACHE_SECONDS)
    with _lock:
        if cache.get("status_bucket") != bucket:
            with db_session() as session:
                version, stations = _stations(session)
                current = {s.station_id: s for s in session.scalars(select(BikeStatus))}
                feed = session.get(SourceData, "bike_status")
            if not stations or not current or feed is None:
                return error_response(503, NOT_READY)
            rows = []
            for station in stations:
                s = current.get(station.station_id)
                rows.append(None if s is None else [s.bikes, s.ebikes, s.docks, station_state(s.bikes, s.docks, s.in_service)])
            cache["status"] = {
                "version": version,
                **data_age(moment, feed.data_time),
                "refresh_seconds": STATUS_REFRESH_SECONDS,
                "fields": ["bikes", "ebikes", "docks", "state"],
                "stations": rows,
                "area_fields": ["area", "stations", "bikes", "ebikes", "empty", "level"],
                "areas": build_areas([(st, current[st.station_id]) for st in stations if st.station_id in current]),
            }
            cache["status_bucket"] = bucket
        body = dict(cache["status"])
    # The age is worked out again for this very moment.
    feed_time = body["data_time"]
    if feed_time is not None:
        body["age_seconds"] = max(0, round(moment.timestamp() - feed_time))
        body["stale"] = body["age_seconds"] > thresholds.STALE_AFTER.total_seconds()
    response = jsonify(body)
    response.cache_control.public = True
    response.cache_control.max_age = STATUS_MAX_AGE
    return _private(response)


def usual_bikes(session, station_id: str, moment) -> float | None:
    """How many bikes this station usually has at this hour of the week: the
    average over earlier weeks, if we have at least a few of them."""
    this_hour = floor_hour(moment)
    weeks, samples, bikes = session.execute(
        select(func.count(), func.sum(BikeHourly.samples), func.sum(BikeHourly.bikes_sum)).where(
            BikeHourly.station_id == station_id,
            BikeHourly.hour_of_week == hour_of_week(moment),
            BikeHourly.hour_start < this_hour,
            BikeHourly.hour_start >= this_hour - timedelta(days=thresholds.BIKE_HOURLY_KEEP_DAYS),
            BikeHourly.samples >= 30,  # at least half an hour of data in that hour
        )
    ).one()
    if weeks < thresholds.BIKE_USUAL_MIN_WEEKS or not samples:
        return None
    return bikes / samples


def compared_to_usual(bikes: int, usual: float | None) -> str | None:
    if usual is None:
        return None
    if bikes <= usual / 2 and usual - bikes >= thresholds.BIKE_USUAL_MIN_DIFFERENCE:
        return "emptier than usual"
    if bikes >= usual * 1.5 and bikes - usual >= thresholds.BIKE_USUAL_MIN_DIFFERENCE:
        return "fuller than usual"
    return "about usual"


@bikes_api.get("/stations/<station_id>")
def station(station_id: str):
    if not STATION_ID.fullmatch(station_id):
        return error_response(404)
    moment = now()
    with db_session() as session:
        info = session.get(BikeStation, station_id)
        current = session.get(BikeStatus, station_id)
        feed = session.get(SourceData, "bike_status")
        if info is None or current is None:
            return error_response(404)
        usual = usual_bikes(session, station_id, moment) if current.in_service else None
    state = station_state(current.bikes, current.docks, current.in_service)
    response = jsonify({
        "id": info.station_id,
        "name": info.name,
        "region": info.region,
        "capacity": info.capacity,
        "state": state,
        "bikes": current.bikes,
        "ebikes": current.ebikes,
        "classic": current.bikes - current.ebikes,
        "docks": current.docks,
        "reported_at": iso(current.reported_at),
        **data_age(moment, feed.data_time if feed else None),
        "usual_bikes": round(usual, 1) if usual is not None else None,
        "compared_to_usual": compared_to_usual(current.bikes, usual) if state != "closed" else None,
    })
    response.cache_control.public = True
    response.cache_control.max_age = STATUS_MAX_AGE
    return _private(response)
