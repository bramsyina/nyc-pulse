"""Our own speed measurement: how fast do buses drive on each corridor right now?

Every 30 seconds we know how far each bus got along its path. The part of that step that lies
on a corridor counts for it: all meters added up, divided by all seconds added up. Standing at
stops, at lights and in traffic counts too, because a rider waits there as well.

GPS noise mostly cancels out: when a position is a bit too far, the next step is a bit too
short. That's why small steps back count as negative meters instead of being dropped.
"""

from collections import defaultdict
from dataclasses import dataclass

import numpy as np

from nyc_pulse.buses.paths import Path
from nyc_pulse.buses.speeds import sample
from nyc_pulse.buses.tracking import Step

CELL_M = 15  # the corridors are drawn on squared paper with squares this big
SAMPLE_M = 20
GAP_M = 60  # a path that leaves the line this briefly is still on the corridor
SHORTEST_M = 150  # shorter than this is a bus crossing the corridor, not driving along it
TRIP_ENDS_M = 150  # buses wait at the first and last stop of a trip: that's a break, not traffic
MPH = 2.23694  # meters per second -> miles per hour


@dataclass
class Zone:
    """The part of a bus path that lies on a corridor."""

    corridor: int
    start: float
    end: float


@dataclass
class Driven:
    meters: float = 0.0
    seconds: float = 0.0
    steps: int = 0


def _keys(points: np.ndarray) -> np.ndarray:
    """One number per square of the squared paper."""
    squares = np.floor(points / CELL_M).astype(np.int64)
    return squares[:, 0] * 1_000_000 + squares[:, 1]


class CorridorPaper:
    """All corridors on squared paper, so looking up a path costs almost nothing."""

    def __init__(self, corridors: list[dict]):
        self.squares = {}
        for c in corridors:
            points = np.vstack([sample(Path(line), 10) for line in c["lines"]])
            around = [points + [dx * CELL_M, dy * CELL_M] for dx in (-1, 0, 1) for dy in (-1, 0, 1)]
            self.squares[c["id"]] = np.unique(_keys(np.vstack(around)))

    def zones(self, path: Path) -> list[Zone]:
        """Where a bus path drives along a corridor."""
        points = sample(path, SAMPLE_M)
        along, keys = np.linspace(0, path.meters, len(points)), _keys(points)
        zones = []
        for number, squares in self.squares.items():
            spots = along[np.isin(keys, squares)]
            if not len(spots):
                continue
            for run in np.split(spots, np.nonzero(np.diff(spots) > GAP_M)[0] + 1):
                start, end = max(float(run[0]), TRIP_ENDS_M), min(float(run[-1]), path.meters - TRIP_ENDS_M)
                if end - start >= SHORTEST_M:
                    zones.append(Zone(number, start, end))
        return zones


def share_inside(step: Step, zone: Zone) -> float:
    """How much of a step lies inside a zone, 0 to 1."""
    low, high = sorted((step.start, step.end))
    if high - low < 1:  # standing still
        return 1.0 if zone.start <= low <= zone.end else 0.0
    return max(0.0, min(high, zone.end) - max(low, zone.start)) / (high - low)


def add_up(steps: list[Step], zones_of) -> dict[int, Driven]:
    """Meters and seconds per corridor. zones_of(pattern) gives the zones of a bus path."""
    totals: dict[int, Driven] = defaultdict(Driven)
    for step in steps:
        for zone in zones_of(step.pattern):
            share = share_inside(step, zone)
            if share:
                driven = totals[zone.corridor]
                driven.meters += share * (step.end - step.start)
                driven.seconds += share * step.seconds
                driven.steps += 1
    return dict(totals)


def mph(meters: float, seconds: float) -> float:
    return max(0.0, meters / seconds * MPH) if seconds else 0.0
