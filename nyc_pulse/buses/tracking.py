"""From one position to the next: is the bus moving, how fast, and how far may we draw it?

Two users: the map (a believable speed for each bus right now) and our own speed
measurement (meters and seconds per corridor, see corridors/measure.py).
"""

import zlib
from dataclasses import dataclass, field

from nyc_pulse.buses.feed import BusFix
from nyc_pulse.buses.paths import Path

SPEED_WINDOW_S = 100  # the drawn speed is the average over about this long, stops and lights included
MAX_SPEED = 27.0  # meters per second, 60 mph: anything faster is a jump in the data
MAX_GAP_S = 150  # with a longer silence we don't know what the bus did in between
MAX_STEP_BACK_M = 300  # small steps back are corrections; a bigger one is a different place
DRAW_AHEAD_S = 75  # never draw a bus further ahead than it could drive in this time...
DRAW_AHEAD_MIN_M = 60


@dataclass
class Step:
    """What one bus did between two positions."""

    pattern: int
    start: float  # meters along the path; end can be a bit smaller (a correction)
    end: float
    seconds: int


@dataclass
class Tracked:
    """A bus we're following."""

    fix: BusFix
    pattern: int | None  # None: its trip isn't in the timetable, or it's off its path
    meters: float
    history: list[tuple[int, float]] = field(default_factory=list)  # [(time, meters)], this trip only

    @property
    def speed(self) -> float:
        """Meters per second over the last minute and a half."""
        (t0, m0), (t1, m1) = self.history[0], self.history[-1]
        return min(MAX_SPEED, max(0.0, (m1 - m0) / (t1 - t0))) if t1 > t0 else 0.0


def follow(last: Tracked | None, fix: BusFix, pattern: int | None, path: Path | None) -> tuple[Tracked, Step | None]:
    """Add a new position. The step is None when the two positions don't belong together."""
    if path is None:
        return Tracked(fix, None, 0.0, [(fix.at, 0.0)]), None
    same_trip = last is not None and last.fix.trip == fix.trip and last.pattern == pattern
    meters = path.locate(fix.lon, fix.lat, last.meters if same_trip else None, fix.next_stop)
    if meters is None:
        return Tracked(fix, None, 0.0, [(fix.at, 0.0)]), None
    fresh = Tracked(fix, pattern, meters, [(fix.at, meters)])
    if not same_trip:
        return fresh, None
    seconds, driven = fix.at - last.fix.at, meters - last.meters
    if seconds <= 0:
        return last, None  # nothing new
    if seconds > MAX_GAP_S or driven > MAX_SPEED * seconds + 50 or driven < -MAX_STEP_BACK_M:
        return fresh, None
    fresh.history = [*[h for h in last.history if h[0] >= fix.at - SPEED_WINDOW_S], (fix.at, meters)]
    return fresh, Step(pattern, last.meters, meters, seconds)


def draw_limit(bus: Tracked, path: Path) -> float:
    """How far along its path we may draw this bus before we hear from it again: never past its
    next stop, and never further than it could have driven in a minute or so."""
    ahead = path.next_stops(bus.meters, bus.fix.next_stop)
    stop = ahead[0][1] if ahead else path.meters
    reach = bus.meters + max(DRAW_AHEAD_MIN_M, bus.speed * DRAW_AHEAD_S)
    return max(bus.meters, min(stop, reach))


def trip_mark(trip: str) -> int:
    """A short number standing for a long trip name, to tie a bus to its arrival times."""
    return zlib.crc32(trip.encode())
