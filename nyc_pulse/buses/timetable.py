"""MTA's bus timetable (static GTFS) -> the path, stops and destination of every trip.

MTA publishes six zip files, roughly one per borough, about four times a year. We only
keep what the live buses need:

    bus_patterns  one row per path: route, direction, destination, the line itself, its stops
    bus_trips     trip number -> path (the live feed only gives the trip number)
    bus_stops     every stop: name, place, routes

The files are big (up to 164 MB unpacked), so they're read line by line, one at a time.
"""

import csv
import io
import json
import zipfile
from dataclasses import dataclass, field

import numpy as np

from nyc_pulse.buses.names import is_express, route_key
from nyc_pulse.buses.paths import CITY, Path
from nyc_pulse.fetcher.map_data import simplify

FILES = ["m", "b", "bx", "q", "si", "busco"]  # busco: the MTA Bus Company's routes
URL = "https://rrgtfsfeeds.s3.amazonaws.com/gtfs_{}.zip"
SIMPLIFY_M = 2.0


@dataclass
class Pattern:
    shape: str
    route: str
    direction: int
    headsign: str
    coords: list = field(default_factory=list)  # [(lon, lat), ...], simplified
    stops: list = field(default_factory=list)  # [(stop id, meters), ...]
    meters: float = 0.0
    trips: list = field(default_factory=list)  # trip numbers
    # Places the timetable only uses to keep time, like a bridge ramp: nobody can get on or
    # off there. The state's speeds use them, so they stay in `stops`, but visitors never see them.
    timing_points: set = field(default_factory=set)


def _rows(archive: zipfile.ZipFile, name: str):
    with archive.open(name) as raw:
        yield from csv.DictReader(io.TextIOWrapper(raw, encoding="utf-8-sig"))


def read_stops(archive) -> dict[str, tuple[str, float, float]]:
    return {r["stop_id"]: (" ".join(r["stop_name"].split()), float(r["stop_lon"]), float(r["stop_lat"])) for r in _rows(archive, "stops.txt")}


def read_patterns(archive) -> dict[str, Pattern]:
    """One pattern per shape (MTA gives every variant of a route its own shape)."""
    patterns: dict[str, Pattern] = {}
    for row in _rows(archive, "trips.txt"):
        shape = row.get("shape_id")
        if not shape:
            continue
        if shape not in patterns:
            patterns[shape] = Pattern(shape, route_key(row["route_id"]), int(row["direction_id"] or 0), " ".join(row["trip_headsign"].split()))
        patterns[shape].trips.append(row["trip_id"])
    return patterns


def read_stop_lists(archive, patterns: dict[str, Pattern]) -> dict[str, list[str]]:
    """The stops of each pattern, from its trip with the most stops. Also marks the timing
    points: the stops where none of its trips let anyone on or off (both types are 1)."""
    shape_of = {trip: shape for shape, pattern in patterns.items() for trip in pattern.trips}
    best: dict[str, list] = {}
    open_stops: dict[str, set] = {shape: set() for shape in patterns}

    def keep(trip, rows):
        shape = shape_of.get(trip)
        if shape is not None and len(rows) > len(best.get(shape, [])):
            best[shape] = rows

    with archive.open("stop_times.txt") as raw:
        reader = csv.reader(io.TextIOWrapper(raw, encoding="utf-8-sig"))
        header = next(reader)
        trip_at, stop_at, order_at = (header.index(name) for name in ("trip_id", "stop_id", "stop_sequence"))
        on_at, off_at = (header.index(name) if name in header else None for name in ("pickup_type", "drop_off_type"))
        current, rows, shape = None, [], None
        for line in reader:  # MTA lists the stops trip by trip
            if line[trip_at] != current:
                keep(current, rows)
                current, rows, shape = line[trip_at], [], shape_of.get(line[trip_at])
            rows.append((int(line[order_at]), line[stop_at]))
            closed = on_at is not None and off_at is not None and line[on_at] == line[off_at] == "1"
            if shape is not None and not closed:
                open_stops[shape].add(line[stop_at])
        keep(current, rows)
    for shape, pattern in patterns.items():
        pattern.timing_points = {stop for _, stop in best.get(shape, [])} - open_stops[shape]
    return {shape: [stop for _, stop in sorted(rows)] for shape, rows in best.items()}


def read_shapes(archive, wanted) -> dict[str, list]:
    points: dict[str, list] = {shape: [] for shape in wanted}
    with archive.open("shapes.txt") as raw:
        reader = csv.reader(io.TextIOWrapper(raw, encoding="utf-8-sig"))
        header = next(reader)
        shape_at, order_at, lat_at, lon_at = (header.index(n) for n in ("shape_id", "shape_pt_sequence", "shape_pt_lat", "shape_pt_lon"))
        for line in reader:
            if line[shape_at] in points:
                points[line[shape_at]].append((int(line[order_at]), float(line[lon_at]), float(line[lat_at])))
    return {shape: [(lon, lat) for _, lon, lat in sorted(rows)] for shape, rows in points.items()}


def stop_meters(path: Path, places: list[tuple[float, float]]) -> list[float]:
    """Where each stop sits along the path. Stops come in order, so each is looked for
    after the one before it: that keeps loops at the end of a route right."""
    found, start = [], 0
    for lon, lat in places:
        point = np.array([(lon - CITY.lon0) * CITY.mx, (lat - CITY.lat0) * CITY.my])
        steps, lengths, xy = path.steps[start:], path.lengths[start:], path.xy[start:-1]
        t = np.clip(((point - xy) * steps).sum(axis=1) / lengths**2, 0, 1)
        away = np.hypot(*(xy + steps * t[:, None] - point).T)
        i = int(np.nonzero(away <= away.min() + 25)[0][0])  # the first place about this close
        # ...and on that stretch of road, the exact closest point.
        while i + 1 < len(away) and away[i + 1] < away[i]:
            i += 1
        meters = float(path.along[start + i] + t[i] * lengths[i])
        found.append(max(meters, found[-1] if found else 0.0))
        start += i
    return found


def read_timetable(zip_path) -> tuple[list[Pattern], dict[str, tuple]]:
    """(patterns, stops) of one of the six files. Patterns we can't draw are left out."""
    with zipfile.ZipFile(zip_path) as archive:
        stops = read_stops(archive)
        patterns = read_patterns(archive)
        stop_lists = read_stop_lists(archive, patterns)
        shapes = read_shapes(archive, patterns)
    result = []
    for shape, pattern in sorted(patterns.items()):
        coords = [point for i, point in enumerate(shapes[shape]) if i == 0 or point != shapes[shape][i - 1]]
        stop_ids = [stop for stop in stop_lists.get(shape, []) if stop in stops]
        if len(coords) < 2 or len(stop_ids) < 2:
            continue
        path = Path(coords)
        meters = stop_meters(path, [stops[stop][1:] for stop in stop_ids])
        pattern.meters = round(path.meters, 1)
        pattern.stops = [(stop, round(at, 1)) for stop, at in zip(stop_ids, meters)]
        pattern.coords = [coords[i] for i in simplify(path.xy.tolist(), SIMPLIFY_M)]
        result.append(pattern)
    return result, stops


def routes_by_stop(patterns: list[Pattern]) -> dict[str, set[str]]:
    routes: dict[str, set[str]] = {}
    for pattern in patterns:
        # Express coaches often only let people off; the first and last half would need a rule
        # of their own, so they simply count at every stop they call at.
        for stop, _ in pattern.stops:
            if stop in pattern.timing_points:
                continue
            routes.setdefault(stop, set()).add(pattern.route)
    return routes


def sorted_routes(routes) -> str:
    """Local routes first, then express, each in reading order (B4 before B41)."""
    def order(route):
        digits = "".join(c for c in route if c.isdigit())
        return (is_express(route), route.rstrip("+0123456789"), int(digits or 0), route)

    return json.dumps(sorted(routes, key=order), separators=(",", ":"))
