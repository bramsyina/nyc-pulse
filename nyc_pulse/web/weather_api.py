"""Weather for our map: GET /api/weather/now

    radar   where it's raining or snowing now: [lon, lat, mm per hour, kind]
            per wet 1 km cell, plus how old the radar picture is
    areas   six points around the city, each with its next 12 hours

The fetcher stores both as ready-made JSON (see fetcher/weather.py); this
just adds the ages and drops hours that are already over.
"""

import json
import threading
from datetime import datetime, timedelta, timezone

from flask import Blueprint, current_app, jsonify
from sqlalchemy import select

from nyc_pulse.db import SourceData
from nyc_pulse.fetcher.weather import AREA_CENTERS, AREAS
from nyc_pulse.web.context import data_age, db_session, now
from nyc_pulse.web.security import error_response

weather_api = Blueprint("weather_api", __name__, url_prefix="/api/weather")

MAX_AGE = 60
HOURS_SHOWN = 12
FORECAST_STALE_AFTER = timedelta(hours=3)  # forecasts are fine for a while, but not forever
CACHE_SECONDS = 15

_lock = threading.Lock()


def _from_seconds(seconds: int | None) -> datetime | None:
    return datetime.fromtimestamp(seconds, tz=timezone.utc) if seconds is not None else None


def _radar(row: SourceData | None, moment) -> dict | None:
    if row is None or row.body is None:
        return None
    body = json.loads(row.body)
    return {**data_age(moment, row.data_time), **body}


def _area(slug: str, name: str, lat: float, lon: float, row: SourceData | None, moment) -> dict:
    hours = json.loads(row.body) if row is not None and row.body else []
    now_seconds = moment.timestamp()
    hours = [hour for hour in hours if hour["end"] > now_seconds][:HOURS_SHOWN]
    fetched = row.fetched_at if row is not None else None
    return {
        "id": slug,
        "name": name,
        "lon": lon,
        "lat": lat,
        # [lon, lat] points the map uses to tell which area it's looking at
        "centers": [[lon, lat]] + [[c_lon, c_lat] for c_lat, c_lon in AREA_CENTERS.get(slug, [])],
        "hours": hours,
        "stale": fetched is None or moment - fetched > FORECAST_STALE_AFTER or not hours,
    }


@weather_api.get("/now")
def weather_now():
    moment = now()
    cache = current_app.extensions.setdefault("nyc_pulse_weather", {})
    bucket = int(moment.timestamp() // CACHE_SECONDS)
    with _lock:
        if cache.get("bucket") != bucket:
            names = ["radar"] + [f"forecast:{slug}" for slug, *_ in AREAS]
            with db_session() as session:
                rows = {row.name: row for row in session.scalars(select(SourceData).where(SourceData.name.in_(names)))}
            areas = [_area(slug, name, lat, lon, rows.get(f"forecast:{slug}"), moment) for slug, name, lat, lon in AREAS]
            radar = _radar(rows.get("radar"), moment)
            if radar is None and all(not area["hours"] for area in areas):
                return error_response(503, "The weather isn't ready yet. Try again in a few minutes.")
            cache["body"] = {"radar": radar, "areas": areas}
            cache["bucket"] = bucket
        body = cache["body"]
    if body["radar"] is not None:  # the age for this very moment, not the cached one
        body = {**body, "radar": {**body["radar"], **data_age(moment, _from_seconds(body["radar"]["data_time"]))}}
    response = jsonify(body)
    response.cache_control.public = True
    response.cache_control.max_age = MAX_AGE
    return response
