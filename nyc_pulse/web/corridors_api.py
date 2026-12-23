"""The corridors for the map: their lines (rarely change) and their speeds (change all the time).

For our own map only, like the other /api/map endpoints. The numbers and words come from
corridor_data.py, the same as on the pages.
"""

from flask import Blueprint, jsonify, request

from nyc_pulse.buses.corridors import all_corridors
from nyc_pulse.web import corridor_data
from nyc_pulse.web.context import db_session, now

corridors_api = Blueprint("corridors_api", __name__, url_prefix="/api/map")

LINES_MAX_AGE = 3600
SPEEDS_MAX_AGE = 60


def _cached(body, seconds: int):
    response = jsonify(body)
    response.cache_control.public = True
    response.cache_control.max_age = seconds
    return response


@corridors_api.get("/corridors")
def lines():
    response = _cached({"corridors": [{"id": c["id"], "lines": c["lines"]} for c in all_corridors()]}, LINES_MAX_AGE)
    response.add_etag()
    return response.make_conditional(request)


@corridors_api.get("/corridor-speeds")
def corridor_speeds():
    moment = now()
    with db_session() as session:
        views = corridor_data.all_views(session, moment)
        newest = corridor_data.newest_month(session)
    return _cached({"newest": newest, "corridors": [
        {"id": v.id, "name": v.name, "boroughs": v.boroughs, "place_in": v.place_in, "from_to": v.route_text, "ends": v.ends_text, "status": v.status,
         "finished": v.finished["date"] if v.finished else None, "verdict": v.verdict, "why": v.why, "before": v.before, "now": v.now,
         "change": corridor_data.percent(v.change) if v.change is not None else None, "context": corridor_data.percent(v.context) if v.context is not None else None,
         "trips": v.trips_before + v.trips_now,
         "own": {"mph": round(v.own.mph, 1), "minutes": v.own.bus_minutes, "since": corridor_data.hour_text(v.own.since)} if v.own else None}
        for v in views]}, SPEEDS_MAX_AGE)
