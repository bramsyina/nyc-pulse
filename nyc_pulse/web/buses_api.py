"""Live buses for our map. All data comes from our own database, never straight from MTA.

    GET /api/map/buses/<x>/<y>       the buses in one map square, each with the piece of
                                     its path it may drive until we hear from it again
    GET /api/map/bus/<number>        one bus: route, destination, next stops with times
    GET /api/map/bus-stops/<x>/<y>   the stops in one (smaller) map square
    GET /api/map/bus-stops/next?ids= the next buses at up to five stops

Arrival times are only downloaded while the map is being used. Until they're there, the
answers go by position alone: which stop is next, how many stops away a bus is.
"""

import json
import threading
from collections import defaultdict
from datetime import datetime

from flask import Blueprint, current_app, jsonify, request
from sqlalchemy import select

from nyc_pulse.buses.cells import BUS_ZOOM, STOP_ZOOM, cell
from nyc_pulse.buses.names import route_label
from nyc_pulse.buses.paths import SCALE, Path, unpack, unpack_stops
from nyc_pulse.db import BusPattern, BusStop, SourceData
from nyc_pulse.fetcher.buses import FORGET_AFTER_S, LIVE, LIVE_FIELDS, TIMES
from nyc_pulse.thresholds import BUS_NOT_LIVE_AFTER, BUS_TIMES_TRUSTED
from nyc_pulse.web.context import db_session, now
from nyc_pulse.web.map_used import note_map_used
from nyc_pulse.web.security import bad_request, error_response

buses_api = Blueprint("buses_api", __name__, url_prefix="/api/map")

REFRESH_SECONDS = 30  # the fetcher's own pace
MAX_AGE = 10
STOPS_MAX_AGE = 3600
BEHIND_M = 700  # the path also covers where the bus came from: on screen it may still be there
MAX_STOPS_ASKED = 5
NEXT_STOPS = 6
NEXT_BUSES = 6
HOUR = 3600

_lock = threading.Lock()


def _memory() -> dict:
    return current_app.extensions.setdefault("nyc_pulse_buses", {"paths": {}})


def _latest(session, name: str) -> tuple | None:
    """(fetched_at, data_time) of a stored feed, without reading the big text itself."""
    row = session.execute(select(SourceData.fetched_at, SourceData.data_time).where(SourceData.name == name)).first()
    return tuple(row) if row and row[0] and row[1] else None


def _remembered(session, name: str, build):
    """A stored feed, unpacked once per update and then shared by everyone who asks."""
    latest = _latest(session, name)
    if latest is None:
        return None, None
    memory = _memory()
    if memory.get(f"{name}_at") != latest[0]:
        memory[name] = build(json.loads(session.get(SourceData, name).body or "null"))
        memory[f"{name}_at"] = latest[0]
    return memory[name], latest


def _unpack_live(body: dict) -> dict:
    buses = {row[0]: dict(zip(LIVE_FIELDS, row)) for row in body["buses"]}
    squares = defaultdict(list)
    for bus in buses.values():
        squares[cell(bus["lon"], bus["lat"], BUS_ZOOM)].append(bus)
    return {"buses": buses, "squares": squares}


def _unpack_times(body: list) -> dict:
    """The arrival times, sorted out per bus and per stop."""
    by_bus, by_stop = {}, defaultdict(list)
    for bus, trip, route, pattern, times in body:
        by_bus[(bus, trip)] = dict(map(tuple, times))
        for stop, when in times:
            by_stop[stop].append((when, bus, trip, route, pattern))
    return {"by_bus": by_bus, "by_stop": by_stop}


class Patterns:
    """Paths by id, read from the database the first time a bus needs one. Ids are never
    used twice, so what's in memory can't be out of date."""

    def __init__(self, session, ids):
        self.known = _memory()["paths"]
        missing = sorted({i for i in ids if i} - set(self.known))
        for start in range(0, len(missing), 500):
            for row in session.scalars(select(BusPattern).where(BusPattern.id.in_(missing[start : start + 500]))):
                self.known[row.id] = (Path(unpack(row.coords), unpack_stops(row.stops, public_only=True), row.meters), _destination(row.headsign))

    def path(self, pattern_id: int) -> Path | None:
        return self.known.get(pattern_id, (None, ""))[0]

    def destination(self, pattern_id: int) -> str:
        return self.known.get(pattern_id, (None, ""))[1]


def _destination(headsign: str) -> str:
    """"SELECT BUS EAST SIDE via YORK AV" -> "EAST SIDE via YORK AV": the route name says SBS already."""
    return headsign.removeprefix("SELECT BUS ").removeprefix("LIMITED ").strip()


def _age(moment: datetime, latest: tuple) -> dict:
    """How old the buses are, and when it makes sense to ask again."""
    fetched, made = latest
    age = max(0, round((moment - made).total_seconds()))
    wait = REFRESH_SECONDS + 3 - (moment - fetched).total_seconds()
    return {"now": round(moment.timestamp()), "data_time": round(made.timestamp()), "age_seconds": age,
            "not_live": age > BUS_NOT_LIVE_AFTER.total_seconds(), "next_in": round(min(REFRESH_SECONDS, max(5, wait)))}


def _public(body, max_age: int = MAX_AGE):
    response = jsonify(body)
    response.cache_control.public = True
    response.cache_control.max_age = max_age
    return response


def _steps(points: list) -> list[int]:
    """[lon, lat, then the steps from point to point], in whole 1/100,000 degrees."""
    numbers, last_lon, last_lat = [], 0, 0
    for lon, lat in points:
        lon, lat = round(lon * SCALE), round(lat * SCALE)
        numbers += [lon - last_lon, lat - last_lat]
        last_lon, last_lat = lon, lat
    return numbers


NO_BUSES = "There are no live buses yet. Try again in a few minutes."
AREA_FIELDS = ["bus", "route", "at", "bearing", "lon", "lat", "trip", "meters", "speed", "limit", "path_from", "path_to", "path"]


@buses_api.get("/buses/<int:x>/<int:y>")
def buses_in_square(x: int, y: int):
    moment = now()
    note_map_used(moment)
    with db_session() as session, _lock:
        live, latest = _remembered(session, LIVE, _unpack_live)
        if live is None:
            return error_response(503, NO_BUSES)
        here = live["squares"].get((x, y), [])
        patterns = Patterns(session, [bus["pattern"] for bus in here])
        rows = []
        for bus in here:
            if moment.timestamp() - bus["at"] > FORGET_AFTER_S:
                continue
            row = [bus["bus"], route_label(bus["route"]), bus["at"], bus["bearing"], bus["lon"], bus["lat"], bus["trip"]]
            path = patterns.path(bus["pattern"])
            if path is not None:
                start = max(0, bus["meters"] - BEHIND_M)
                row += [bus["meters"], bus["speed"], bus["limit"], start, bus["limit"], _steps(path.piece(start, bus["limit"]))]
            rows.append(row)
    return _public({**_age(moment, latest), "fields": AREA_FIELDS, "buses": rows})


def _fresh_times(session, moment: datetime):
    """The arrival times, or None when they're missing or too old to trust."""
    times, latest = _remembered(session, TIMES, _unpack_times)
    if times is None or moment - latest[1] > BUS_TIMES_TRUSTED:
        return None
    return times


@buses_api.get("/bus/<number>")
def one_bus(number: str):
    moment = now()
    note_map_used(moment)
    with db_session() as session, _lock:
        live, latest = _remembered(session, LIVE, _unpack_live)
        bus = live["buses"].get(number) if live else None
        if bus is None or moment.timestamp() - bus["at"] > FORGET_AFTER_S:
            return error_response(404, "This bus isn't in the live data any more.")
        patterns = Patterns(session, [bus["pattern"]])
        path = patterns.path(bus["pattern"])
        ahead = path.next_stops(bus["meters"], bus["next_stop"])[:NEXT_STOPS] if path else []
        names = dict(session.execute(select(BusStop.stop_id, BusStop.name).where(BusStop.stop_id.in_([s for s, _ in ahead]))).all())
        times = _fresh_times(session, moment)
        when = times["by_bus"].get((bus["bus"], bus["trip"]), {}) if times else {}
        body = {
            **_age(moment, latest), "bus": bus["bus"], "route": route_label(bus["route"]),
            "destination": patterns.destination(bus["pattern"]), "position_age": max(0, round(moment.timestamp() - bus["at"])),
            "seats": bus["seats"] or None, "times_ready": bool(when), "lon": bus["lon"], "lat": bus["lat"],
            "stops": [{"id": stop, "name": names.get(stop, "Bus stop"), "meters": max(0, round(at - bus["meters"])), "time": when.get(stop)}
                      for stop, at in ahead],
        }
    return _public(body)


@buses_api.get("/bus-stops/<int:x>/<int:y>")
def stops_in_square(x: int, y: int):
    with db_session() as session:
        rows = session.scalars(select(BusStop).where(BusStop.cell == f"{x}/{y}").order_by(BusStop.stop_id)).all()
        stops = [[s.stop_id, s.name, round(s.lon, 5), round(s.lat, 5), [route_label(r) for r in json.loads(s.routes)]] for s in rows]
    response = _public({"zoom": STOP_ZOOM, "fields": ["id", "name", "lon", "lat", "routes"], "stops": stops}, STOPS_MAX_AGE)
    response.add_etag()
    return response.make_conditional(request)


def next_buses(stop_id: str, moment: datetime, live: dict | None, times: dict | None, patterns: Patterns) -> list[dict]:
    """Who comes next at this stop: by arrival time when we have it, otherwise by position."""
    second = moment.timestamp()
    approaching = {}
    for bus in (live["buses"].values() if live else []):
        path = patterns.path(bus["pattern"])
        if path is None or second - bus["at"] > FORGET_AFTER_S:
            continue
        ahead = path.next_stops(bus["meters"], bus["next_stop"])
        for i, (stop, at) in enumerate(ahead):
            if stop == stop_id:
                approaching[(bus["bus"], bus["trip"])] = {"stops_away": i, "meters_away": max(0, round(at - bus["meters"])), "bus": bus}
                break
    rows = []
    if times:
        for when, number, trip, route, pattern in times["by_stop"].get(stop_id, []):
            if when < second - 20:
                continue
            near = approaching.get((number, trip))
            rows.append({"route": route_label(route), "destination": patterns.destination(pattern), "bus": number if near else None,
                         "time": when, "stops_away": near["stops_away"] if near else None})
        rows.sort(key=lambda row: row["time"])
    else:
        for (number, _), near in approaching.items():
            bus = near["bus"]
            rows.append({"route": route_label(bus["route"]), "destination": patterns.destination(bus["pattern"]), "bus": number,
                         "time": None, "stops_away": near["stops_away"], "meters_away": near["meters_away"]})
        rows.sort(key=lambda row: row["meters_away"])
    return rows[:NEXT_BUSES]


@buses_api.get("/bus-stops/next")
def next_at_stops():
    ids = [part for part in request.args.get("ids", "").split(",") if part]
    if not ids or len(ids) > MAX_STOPS_ASKED or not all(part.isalnum() and len(part) <= 12 for part in ids):
        raise bad_request(f"ids must be 1 to {MAX_STOPS_ASKED} stop numbers, separated by commas")
    moment = now()
    note_map_used(moment)
    with db_session() as session, _lock:
        stops = {s.stop_id: s for s in session.scalars(select(BusStop).where(BusStop.stop_id.in_(ids)))}
        live, latest = _remembered(session, LIVE, _unpack_live)
        if live is None:
            return error_response(503, NO_BUSES)
        times = _fresh_times(session, moment)
        wanted = {bus["pattern"] for bus in live["buses"].values()}
        if times:
            wanted |= {row[4] for stop in ids for row in times["by_stop"].get(stop, [])}
        patterns = Patterns(session, wanted)
        body = {**_age(moment, latest), "times_ready": times is not None, "stops": [
            {"id": stop, "name": stops[stop].name, "lon": stops[stop].lon, "lat": stops[stop].lat,
             "routes": [route_label(r) for r in json.loads(stops[stop].routes)], "next": next_buses(stop, moment, live, times, patterns)}
            for stop in ids if stop in stops]}
    return _public(body)
