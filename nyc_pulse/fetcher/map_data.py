"""The subway on the map: stations, track segments and routing, from the MTA timetable.

The static GTFS zip (the same one schedule.py reads) has the real track
geometry (shapes.txt), the stations (stops.txt) and, for every trip, the
stations it calls at in order (stop_times.txt). From those we build three
small JSON documents, refreshed with the weekly timetable job:

- stations: one GeoJSON point per station, with the lines that stop there.
- segments: one GeoJSON line per piece of track between two neighbouring
  stations, cut out of the MTA shapes and simplified to a few points. The map
  draws the subway lines from these, and the mini trains slide along them, so
  trains always sit exactly on the drawn lines.
- routing: what the website needs to place a live train: for each stop
  pattern (shape id) the stations in order, the usual previous station per
  line and direction, and the scheduled running time between two neighbours.

Only these results are stored; the zip itself is thrown away.
"""

import csv
import io
import json
import math
import statistics
import zipfile
from collections import Counter, defaultdict
from pathlib import Path

from sqlalchemy import delete

from nyc_pulse.db import MapLayer
from nyc_pulse.lines import LINES_BY_ID, line_for_route

DIRECTION_BY_ID = {"0": "N", "1": "S"}  # NYCT: 0 = northbound, 1 = southbound

# A station further than this from its line's shape is "not on the shape" and
# its segments are drawn as straight lines instead (it hasn't happened yet).
MAX_STATION_DISTANCE_M = 250
# Simplifying the track: drop points that are closer than this to the line
# through their neighbours. 3 m is invisible on the map and saves ~80% of points.
SIMPLIFY_TOLERANCE_M = 3.0
COORD_DECIMALS = 5  # about 1 m; plenty for a map, and short JSON
MAX_RUNTIMES_PER_SEGMENT = 400  # enough for a stable median, keeps memory small


def _read_csv(archive: zipfile.ZipFile, name: str):
    with archive.open(name) as raw:
        yield from csv.DictReader(io.TextIOWrapper(raw, encoding="utf-8-sig"))


def _seconds(text: str) -> int | None:
    """GTFS "25:30:00" -> seconds after the service day's midnight."""
    if not text:
        return None
    hours, minutes, seconds = (int(part) for part in text.split(":"))
    return hours * 3600 + minutes * 60 + seconds


def segment_key(from_station: str, to_station: str) -> str:
    return f"{from_station}>{to_station}"


# --- geometry helpers ------------------------------------------------------


class LocalMeters:
    """Turn lon/lat into flat x/y meters around one point. Over the size of
    New York City the error is far below a meter, and the math stays simple."""

    def __init__(self, lon0: float, lat0: float):
        self.lon0, self.lat0 = lon0, lat0
        self.mx = 111_320 * math.cos(math.radians(lat0))
        self.my = 110_540

    def xy(self, lon: float, lat: float) -> tuple[float, float]:
        return (lon - self.lon0) * self.mx, (lat - self.lat0) * self.my


def _closest_on_segment(p, a, b) -> tuple[float, float]:
    """Distance from p to segment a-b, and how far along it the closest point is (0..1)."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    length2 = dx * dx + dy * dy
    t = 0.0 if length2 == 0 else max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / length2))
    cx, cy = a[0] + t * dx, a[1] + t * dy
    return math.hypot(p[0] - cx, p[1] - cy), t


def locate_stations(line_xy: list, stations_xy: list) -> list:
    """Where each station sits along a shape, as (segment index, fraction), in order.

    Stations are searched for front to back and never before the previous
    one, so a line that passes the same place twice (a loop at a terminal)
    still gets its stations in the right order. None = too far from the shape.
    """
    found, start = [], 0
    for point in stations_xy:
        best = None
        for i in range(start, len(line_xy) - 1):
            distance, t = _closest_on_segment(point, line_xy[i], line_xy[i + 1])
            if best is None or distance < best[0]:
                best = (distance, i, t)
        if best is None or best[0] > MAX_STATION_DISTANCE_M:
            found.append(None)
            continue
        found.append((best[1], best[2]))
        start = best[1]
    return found


def cut_between(coords: list, start: tuple, end: tuple) -> list:
    """The part of a polyline between two located points (index, fraction)."""
    def point_at(index, t):
        (x1, y1), (x2, y2) = coords[index], coords[index + 1]
        return (x1 + (x2 - x1) * t, y1 + (y2 - y1) * t)

    (i, ti), (j, tj) = start, end
    return [point_at(i, ti), *coords[i + 1 : j + 1], point_at(j, tj)]


def simplify(points_xy: list, tolerance: float) -> list[int]:
    """Douglas-Peucker: the indexes of the points worth keeping."""
    keep = {0, len(points_xy) - 1}
    stack = [(0, len(points_xy) - 1)]
    while stack:
        first, last = stack.pop()
        worst, worst_index = 0.0, None
        for i in range(first + 1, last):
            distance, _ = _closest_on_segment(points_xy[i], points_xy[first], points_xy[last])
            if distance > worst:
                worst, worst_index = distance, i
        if worst_index is not None and worst > tolerance:
            keep.add(worst_index)
            stack += [(first, worst_index), (worst_index, last)]
    return sorted(keep)


# --- reading the timetable ---------------------------------------------------


def read_stations(archive) -> tuple[dict, dict]:
    """Stations (parent stops) and a platform -> station lookup."""
    stations, parent_of = {}, {}
    for row in _read_csv(archive, "stops.txt"):
        if row.get("location_type") == "1" or not row.get("parent_station"):
            stations[row["stop_id"]] = {
                "name": row["stop_name"],
                "lon": float(row["stop_lon"]),
                "lat": float(row["stop_lat"]),
            }
        parent_of[row["stop_id"]] = row.get("parent_station") or row["stop_id"]
    return stations, parent_of


def read_trips(archive) -> dict:
    """trip id -> (line, direction, shape id), for the lines we show."""
    trips = {}
    for row in _read_csv(archive, "trips.txt"):
        line = line_for_route(row["route_id"])
        direction = DIRECTION_BY_ID.get(row["direction_id"])
        if line in LINES_BY_ID and direction:
            trips[row["trip_id"]] = (line, direction, row.get("shape_id") or "")
    return trips


def walk_trips(archive, trips: dict, parent_of: dict):
    """Yield (trip id, [(station, arrival s, departure s), ...]) per trip.

    stop_times.txt is grouped by trip in the MTA's file, so we read it as a
    stream instead of holding all 36 MB in memory.
    """
    current_id, rows = None, []
    for row in _read_csv(archive, "stop_times.txt"):
        if row["trip_id"] != current_id:
            if current_id in trips and rows:
                yield current_id, [r[1:] for r in sorted(rows)]
            current_id, rows = row["trip_id"], []
        arrival = _seconds(row["arrival_time"]) or _seconds(row["departure_time"])
        departure = _seconds(row["departure_time"]) or arrival
        station = parent_of.get(row["stop_id"], row["stop_id"])
        rows.append((int(row["stop_sequence"]), station, arrival, departure))
    if current_id in trips and rows:
        yield current_id, [r[1:] for r in sorted(rows)]


def read_shapes(archive, wanted: set) -> dict:
    """shape id -> [(lon, lat), ...] in order, for the shapes we use."""
    points = defaultdict(list)
    for row in _read_csv(archive, "shapes.txt"):
        if row["shape_id"] in wanted:
            points[row["shape_id"]].append(
                (int(row["shape_pt_sequence"]), float(row["shape_pt_lon"]), float(row["shape_pt_lat"]))
            )
    return {shape: [(lon, lat) for _, lon, lat in sorted(rows)] for shape, rows in points.items()}


# --- building the map data -----------------------------------------------------


def build_map_data(zip_path: Path) -> dict:
    """Read the timetable zip and return {"stations", "segments", "routing"} as plain JSON data."""
    with zipfile.ZipFile(zip_path) as archive:
        stations, parent_of = read_stations(archive)
        trips = read_trips(archive)

        patterns = {}  # shape id -> (line, direction, longest station list seen)
        previous_counts = defaultdict(Counter)  # (line, direction, station) -> Counter(previous station)
        runtimes = defaultdict(list)  # (from, to) -> scheduled seconds between them
        lines_at = defaultdict(set)  # station -> lines that stop there
        pairs_of_line = defaultdict(set)  # line -> {(from, to)} in travel direction

        for trip_id, calls in walk_trips(archive, trips, parent_of):
            line, direction, shape_id = trips[trip_id]
            route = [station for station, _, _ in calls]
            if shape_id and len(route) > len(patterns.get(shape_id, (None, None, []))[2]):
                patterns[shape_id] = (line, direction, route)
            for station in route:
                lines_at[station].add(line)
            for (a, _, leaves_a), (b, reaches_b, _) in zip(calls, calls[1:]):
                if a == b:
                    continue
                previous_counts[(line, direction, b)][a] += 1
                pairs_of_line[line].add((a, b))
                if len(runtimes[(a, b)]) < MAX_RUNTIMES_PER_SEGMENT and reaches_b is not None and leaves_a is not None:
                    runtimes[(a, b)].append(reaches_b - leaves_a)

        shapes = read_shapes(archive, set(patterns))
        feed_version = next(_read_csv(archive, "feed_info.txt"), {}).get("feed_version", "unknown")

    segments = build_segments(stations, patterns, shapes, pairs_of_line)
    return {
        "feed_version": feed_version,
        "stations": stations_geojson(stations, lines_at),
        "segments": segments_geojson(segments, pairs_of_line),
        "routing": {
            "patterns": {shape: route for shape, (_, _, route) in sorted(patterns.items())},
            "previous": {
                f"{line}:{direction}:{station}": counts.most_common(1)[0][0]
                for (line, direction, station), counts in sorted(previous_counts.items())
            },
            "seconds": {
                segment_key(a, b): round(statistics.median(values))
                for (a, b), values in sorted(runtimes.items())
                if values and statistics.median(values) > 0
            },
        },
    }


def build_segments(stations: dict, patterns: dict, shapes: dict, pairs_of_line: dict) -> dict:
    """(from, to) -> [(lon, lat), ...]: the track between two neighbouring stations.

    Each piece of track is stored once. We cut southbound patterns first, so
    most segments point "downtown"; that keeps the drawing direction steady
    along a line, which the map needs to place parallel lines side by side.
    """
    if not stations:
        return {}
    first = next(iter(stations.values()))
    flat = LocalMeters(first["lon"], first["lat"])
    segments = {}

    def known(a, b):
        return (a, b) in segments or (b, a) in segments

    ordered = sorted(patterns.items(), key=lambda item: (item[1][1] != "S", item[0]))
    for shape_id, (_, _, route) in ordered:
        coords = shapes.get(shape_id)
        if not coords or len(coords) < 2:
            continue
        line_xy = [flat.xy(lon, lat) for lon, lat in coords]
        route = [s for s in route if s in stations]
        where = locate_stations(line_xy, [flat.xy(stations[s]["lon"], stations[s]["lat"]) for s in route])
        for (a, start), (b, end) in zip(zip(route, where), zip(route[1:], where[1:])):
            if a == b or known(a, b) or start is None or end is None or end < start:
                continue
            piece = cut_between(coords, start, end)
            piece_xy = [flat.xy(lon, lat) for lon, lat in piece]
            segments[(a, b)] = [piece[i] for i in simplify(piece_xy, SIMPLIFY_TOLERANCE_M)]

    # Any neighbours we couldn't cut from a shape: a straight line between them.
    for pairs in pairs_of_line.values():
        for a, b in sorted(pairs):
            if not known(a, b) and a in stations and b in stations:
                segments[(a, b)] = [(stations[a]["lon"], stations[a]["lat"]), (stations[b]["lon"], stations[b]["lat"])]
    return segments


def _rounded(coords) -> list:
    return [[round(lon, COORD_DECIMALS), round(lat, COORD_DECIMALS)] for lon, lat in coords]


def stations_geojson(stations: dict, lines_at: dict) -> dict:
    order = {line_id: i for i, line_id in enumerate(LINES_BY_ID)}
    features = [
        {
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": _rounded([(s["lon"], s["lat"])])[0]},
            "properties": {
                "id": station_id,
                "name": s["name"],
                "lines": sorted(lines_at[station_id], key=order.get),
            },
        }
        for station_id, s in sorted(stations.items())
        if lines_at.get(station_id)  # only stations that trains actually stop at
    ]
    return {"type": "FeatureCollection", "features": features}


def segments_geojson(segments: dict, pairs_of_line: dict) -> dict:
    order = {line_id: i for i, line_id in enumerate(LINES_BY_ID)}
    lines_on = defaultdict(set)
    for line, pairs in pairs_of_line.items():
        for a, b in pairs:
            lines_on[(a, b) if (a, b) in segments else (b, a)].add(line)
    features = [
        {
            "type": "Feature",
            "geometry": {"type": "LineString", "coordinates": _rounded(coords)},
            "properties": {"from": a, "to": b, "lines": sorted(lines_on[(a, b)], key=order.get)},
        }
        for (a, b), coords in sorted(segments.items())
        if lines_on.get((a, b))
    ]
    return {"type": "FeatureCollection", "features": features}


MAP_LAYER_NAMES = ("stations", "segments", "routing")


def save_map_layers(session, data: dict, now) -> None:
    """Replace the stored map data in one transaction."""
    session.execute(delete(MapLayer))
    for name in MAP_LAYER_NAMES:
        body = json.dumps(data[name], separators=(",", ":"))
        session.add(MapLayer(name=name, body=body, feed_version=data["feed_version"], computed_at=now))
    session.commit()
