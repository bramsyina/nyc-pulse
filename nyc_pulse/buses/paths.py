"""The path a bus drives, measured in meters from the start of its trip.

MTA already moves every bus onto its route before sending the position (we measured:
half of them are within 10 cm of the path). So "where is this bus" becomes one number:
how many meters it has driven since the first stop.
"""

import json

import numpy as np

from nyc_pulse.fetcher.map_data import LocalMeters

CITY = LocalMeters(-73.95, 40.73)
SCALE = 100_000  # coordinates are stored as whole numbers, 1 = about 1 meter
SAME_PLACE_M = 3  # paths that cross or double back: places this close count as "just as near"
OFF_ROUTE_M = 60  # further from its path than this: we don't trust the match


class Path:
    """A line of points with the distance driven at each point."""

    def __init__(self, coords: list, stops: list | None = None, meters: float | None = None):
        """coords: [[lon, lat], ...]; stops: [[stop id, meters], ...] in order."""
        self.coords = np.asarray(coords, dtype=float)
        self.xy = np.column_stack([(self.coords[:, 0] - CITY.lon0) * CITY.mx, (self.coords[:, 1] - CITY.lat0) * CITY.my])
        self.steps = np.diff(self.xy, axis=0)
        lengths = np.hypot(self.steps[:, 0], self.steps[:, 1])
        self.lengths = np.where(lengths == 0, 1e-9, lengths)
        self.along = np.concatenate([[0.0], np.cumsum(lengths)])
        self.meters = float(self.along[-1])
        if meters:  # keep the original length: simplifying a path makes it a hair shorter
            self.along *= meters / max(self.meters, 1e-9)
            self.meters = meters
        self.stops = stops or []

    def candidates(self, lon: float, lat: float) -> list[tuple[float, float]]:
        """Every place on the path that is (almost) the closest: [(meters, distance from the path)]."""
        point = np.array([(lon - CITY.lon0) * CITY.mx, (lat - CITY.lat0) * CITY.my])
        t = np.clip(((point - self.xy[:-1]) * self.steps).sum(axis=1) / self.lengths**2, 0, 1)
        away = np.hypot(*(self.xy[:-1] + self.steps * t[:, None] - point).T)
        close = np.nonzero(away <= away.min() + SAME_PLACE_M)[0]
        return [(float(self.along[i] + t[i] * (self.along[i + 1] - self.along[i])), float(away[i])) for i in close]

    def locate(self, lon: float, lat: float, last: float | None = None, next_stop: str | None = None) -> float | None:
        """Meters driven at this position, or None when it isn't on the path.

        A path can pass the same corner twice. Then we take the place that follows on from
        where the bus was, or, for a bus we see for the first time, the one before its next stop.
        """
        found = self.candidates(lon, lat)
        if min(away for _, away in found) > OFF_ROUTE_M:
            return None
        places = [meters for meters, _ in found]
        if len(places) == 1:
            return places[0]
        if last is not None:
            ahead = [m for m in places if m >= last - 30]
            return min(ahead or places, key=lambda m: abs(m - last))
        ahead_of_bus = [m for stop, m in self.stops if stop == next_stop]
        if ahead_of_bus:
            before = [m for m in places if m <= ahead_of_bus[0] + 30]
            return max(before) if before else min(places)
        return places[0]

    def at(self, meters: float) -> tuple[float, float]:
        """(lon, lat) after so many meters."""
        return (float(np.interp(meters, self.along, self.coords[:, 0])), float(np.interp(meters, self.along, self.coords[:, 1])))

    def piece(self, start: float, end: float) -> list[tuple[float, float]]:
        """The points of the path between two distances, both ends included."""
        start, end = max(0.0, start), min(self.meters, max(start, end))
        inside = (self.along > start) & (self.along < end)
        return [self.at(start), *map(tuple, self.coords[inside].tolist()), self.at(end)]

    def next_stops(self, meters: float, stop_id: str | None = None) -> list[tuple[str, float]]:
        """The stops still ahead. The feed names the next stop, which beats measuring when
        the bus stands right at one."""
        for i, (stop, at) in enumerate(self.stops):
            if stop == stop_id and at >= meters - 60:
                return self.stops[i:]
        return [(stop, at) for stop, at in self.stops if at >= meters - 5]


def pack(coords) -> str:
    """Coordinates as short text: whole numbers, each one the step from the one before."""
    numbers, last_lon, last_lat = [], 0, 0
    for lon, lat in coords:
        lon, lat = round(lon * SCALE), round(lat * SCALE)
        numbers += [lon - last_lon, lat - last_lat]
        last_lon, last_lat = lon, lat
    return json.dumps(numbers, separators=(",", ":"))


def unpack(text: str) -> list[list[float]]:
    numbers = np.asarray(json.loads(text), dtype=np.int64).reshape(-1, 2)
    return (np.cumsum(numbers, axis=0) / SCALE).tolist()


def pack_stops(stops, timing_points) -> str:
    """[stop id, meters], with a 1 behind it when it's only a timing point."""
    return json.dumps([[stop, at, 1] if stop in timing_points else [stop, at] for stop, at in stops], separators=(",", ":"))


def unpack_stops(text: str, public_only: bool = False) -> list[tuple[str, float]]:
    """public_only leaves out the timing points, where nobody can get on or off."""
    return [(stop, at) for stop, at, *timing in json.loads(text) if not (public_only and timing)]
