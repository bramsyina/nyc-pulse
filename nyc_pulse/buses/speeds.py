"""Official bus speeds on the 50 corridors: a fair comparison of before and now.

The state publishes, for every month, how long buses took between two timing stops ("a stretch"):
one average per route, stretch, weekday and hour (dataset kufs-yh3x on data.ny.gov).

What makes the comparison fair:
- the same months, weekdays and hours in both years: a cell only counts when both years have it
- both years get the same weight, the average number of bus trips. So more buses at a fast
  hour can't look like faster buses.
- weekdays with a public holiday in that month are left out in both years. The data has one
  average per weekday per month, so a single holiday can't be taken out on its own.
"""

import csv
import io
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta

import numpy as np

from nyc_pulse.buses.names import is_express, route_key
from nyc_pulse.buses.paths import CITY, Path

DATASET = "https://data.ny.gov/resource/kufs-yh3x.csv"
SOURCE_PAGE = "https://data.ny.gov/d/kufs-yh3x"
COLUMNS = ["day_of_week", "hour_of_day", "route_id", "direction", "borough", "route_type", "timepoint_stop_id",
           "next_timepoint_stop_id", "road_distance", "average_travel_time", "bus_trip_count"]
DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday"]
HOURS = range(7, 19)  # 7 AM to 7 PM
BEFORE_YEAR, NOW_YEAR = 2025, 2026
COMPARE_MONTHS = (8, 9, 10, 11)  # the plan came out in July 2026, so July itself is left out
EARLIER_MONTHS = (1, 2, 3, 4, 5, 6)  # the same comparison for the months before the plan
TEST_MONTHS = (3, 4, 5, 6)  # as many months as we compare, but before the plan: a test of our own rule

ON_CORRIDOR_M = 35  # a stretch lies on a corridor where it's this close to the corridor's line
SHARE_ON_CORRIDOR = 0.7  # at least this much of a stretch must lie on the corridor...
SHARE_PARTLY = 0.5  # ...or this much, when too little would be left without it (the site says so)
SHARE_ELSEWHERE = 0.3  # "all other streets": at most this much on any corridor
MAX_MPH = 45  # faster than this can't be a city bus: a mistake in the data

# When we say "too early to tell" instead of showing a number
MIN_MONTHS = 3
MIN_TRIPS_PER_MONTH = 500  # with fewer trips, chance alone moves a month's speed by about 2%
MIN_COVERAGE = 0.6  # of the corridor's length
CLEAR_CHANGE = 2.0  # percent: a smaller change is "no clear change"

Stretch = tuple[str, str, str]  # route, from stop, to stop


def public_holidays(year: int) -> list[date]:
    """Federal holidays, plus Election Day (a holiday in New York State)."""

    def nth(month: int, weekday: int, n: int) -> date:
        first = date(year, month, 1)
        return first + timedelta(days=(weekday - first.weekday()) % 7 + 7 * (n - 1))

    memorial = date(year, 5, 31)
    memorial -= timedelta(days=memorial.weekday())
    fixed = [date(year, 1, 1), date(year, 6, 19), date(year, 7, 4), date(year, 11, 11), date(year, 12, 25)]
    # On a Saturday it's observed on Friday, on a Sunday on Monday.
    fixed = [day + timedelta(days={5: -1, 6: 1}.get(day.weekday(), 0)) for day in fixed]
    return sorted([*fixed, nth(1, 0, 3), nth(2, 0, 3), memorial, nth(9, 0, 1), nth(10, 0, 2), nth(11, 0, 1) + timedelta(days=1), nth(11, 3, 4)])


def holiday_weekdays(month: int, years: tuple[int, ...]) -> set[str]:
    """Weekdays that had a public holiday in this month, in any of these years."""
    return {DAYS[day.weekday()] for year in years for day in public_holidays(year) if day.month == month and day.weekday() < 5}


def query(year: int, month: int, day: str, hour: int) -> dict:
    """What to ask data.ny.gov for one weekday and hour of a month. Small questions are fast there."""
    when = f"timestamp='{year}-{month:02}-01T{hour:02}:00:00.000' and day_of_week='{day}'"
    return {"$select": ",".join(COLUMNS), "$where": when, "$limit": 50000}


@dataclass(slots=True)
class Row:
    """One average: this stretch, in this month, on this weekday, in this hour."""

    stretch: Stretch
    borough: str
    day: str
    hour: int
    miles: float
    minutes: float
    trips: int


def read_rows(text: str) -> list[Row]:
    """The rows we can use from one download. Broken rows and express buses are left out."""
    rows = []
    for r in csv.DictReader(io.StringIO(text)):
        try:
            route, miles, minutes, trips = route_key(r["route_id"]), float(r["road_distance"]), float(r["average_travel_time"]), int(float(r["bus_trip_count"]))
            hour = int(float(r["hour_of_day"]))
        except (KeyError, TypeError, ValueError):
            continue
        if is_express(route) or r["route_type"] in ("Express", "School") or r["day_of_week"] not in DAYS or hour not in HOURS:
            continue
        if miles <= 0 or minutes <= 0 or trips <= 0 or miles / minutes * 60 > MAX_MPH:
            continue
        rows.append(Row((route, r["timepoint_stop_id"], r["next_timepoint_stop_id"]), r["borough"], r["day_of_week"], hour, miles, minutes, trips))
    return rows


# --- which stretches lie on which corridor -------------------------------------------------


class NearLines:
    """Answers quickly: which of these points are close to these lines?"""

    def __init__(self, lines: list, reach: float = ON_CORRIDOR_M):
        self.reach = reach
        self.points = np.vstack([sample(Path(line), 10) for line in lines])
        self.low, self.high = self.points.min(axis=0) - reach, self.points.max(axis=0) + reach

    def near(self, points: np.ndarray) -> np.ndarray:
        result = np.zeros(len(points), dtype=bool)
        maybe = np.nonzero(((points >= self.low) & (points <= self.high)).all(axis=1))[0]
        for i in range(0, len(maybe), 500):
            some = maybe[i : i + 500]
            gaps = points[some][:, None, :] - self.points[None, :, :]
            result[some] = ((gaps**2).sum(axis=2).min(axis=1)) <= self.reach**2
        return result


def sample(path: Path, every: float) -> np.ndarray:
    """Points along a path, in meters, about this far apart."""
    along = np.linspace(0, path.meters, max(2, int(path.meters / every) + 1))
    return np.column_stack([np.interp(along, path.along, path.xy[:, 0]), np.interp(along, path.along, path.xy[:, 1])])


def stretch_piece(patterns: list[Path], start: str, end: str) -> list | None:
    """The line a bus drives between two stops: the shortest one among the route's paths."""
    best = None
    for path in patterns:
        starts, ends = [m for s, m in path.stops if s == start], [m for s, m in path.stops if s == end]
        for a in starts:
            for b in ends:
                if b > a and (best is None or b - a < best[0]):
                    best = (b - a, path, a, b)
    return best[1].piece(best[2], best[3]) if best else None


def shares_on(piece: list, corridors: dict[int, NearLines]) -> dict[int, float]:
    """How much of a stretch lies on each corridor (only the ones it touches)."""
    points = sample(Path(piece), 25)
    shares = {number: float(lines.near(points).mean()) for number, lines in corridors.items()}
    return {number: share for number, share in shares.items() if share > 0}


def coverage(corridor_lines: list, pieces: list) -> float:
    """How much of a corridor's length the measured stretches cover, 0 to 1."""
    if not pieces:
        return 0.0
    points = np.vstack([sample(Path(line), 25) for line in corridor_lines])
    return float(NearLines(pieces).near(points).mean())


def choose_stretches(corridor_lines: list, shares: dict[Stretch, float], pieces: dict[Stretch, list]) -> tuple[list[Stretch], float, bool]:
    """The stretches that stand for a corridor: (stretches, coverage, partly outside it?).

    The state's timing stops are often a mile apart, so a stretch rarely starts and ends
    exactly where a corridor does."""
    for least, partly in ((SHARE_ON_CORRIDOR, False), (SHARE_PARTLY, True)):
        chosen = sorted(s for s, share in shares.items() if share >= least)
        covered = coverage(corridor_lines, [pieces[s] for s in chosen])
        if covered >= MIN_COVERAGE:
            break
    return chosen, covered, partly


# --- the comparison ---------------------------------------------------------------------------


@dataclass
class Pair:
    """The same cells in two years, added up."""

    miles: float = 0.0  # trips x miles, the same for both years
    minutes_before: float = 0.0
    minutes_now: float = 0.0
    trips_before: int = 0
    trips_now: int = 0
    cells: int = 0

    def add(self, before: Row, now: Row) -> None:
        weight = (before.trips + now.trips) / 2
        # The measured distance can differ a little between the years, so compare speeds
        # over the same distance.
        miles = (before.miles + now.miles) / 2
        self.miles += weight * miles
        self.minutes_before += weight * miles * before.minutes / before.miles
        self.minutes_now += weight * miles * now.minutes / now.miles
        self.trips_before += before.trips
        self.trips_now += now.trips
        self.cells += 1

    def plus(self, other: "Pair") -> "Pair":
        return Pair(*(getattr(self, f) + getattr(other, f) for f in self.__dataclass_fields__))

    @property
    def before(self) -> float:
        return self.miles / self.minutes_before * 60 if self.minutes_before else 0.0

    @property
    def now(self) -> float:
        return self.miles / self.minutes_now * 60 if self.minutes_now else 0.0

    @property
    def change(self) -> float:
        """In percent."""
        return (self.now / self.before - 1) * 100 if self.before else 0.0


def pair_month(before: list[Row], now: list[Row], skip_days: set[str]) -> dict[Stretch, Pair]:
    """One month in two years: only cells that both have, without the holiday weekdays."""
    first = {(r.stretch, r.day, r.hour): r for r in before if r.day not in skip_days}
    pairs: dict[Stretch, Pair] = defaultdict(Pair)
    for r in now:
        match = first.get((r.stretch, r.day, r.hour))
        if match:
            pairs[r.stretch].add(match, r)
    return dict(pairs)


def total(pairs: list[Pair]) -> Pair:
    result = Pair()
    for pair in pairs:
        result = result.plus(pair)
    return result


def with_enough_trips(months: list[Pair]) -> list[Pair]:
    return [m for m in months if min(m.trips_before, m.trips_now) >= MIN_TRIPS_PER_MONTH]


def direction(months: list[Pair]) -> str:
    """"faster" or "slower" only when the change is big enough and every month agrees."""
    change, each = total(months).change, [m.change for m in with_enough_trips(months)]
    if abs(change) < CLEAR_CHANGE or not each:
        return "no clear change"
    if all(c > 0 for c in each) and change > 0:
        return "faster"
    if all(c < 0 for c in each) and change < 0:
        return "slower"
    return "no clear change"


def verdict(months: list[Pair], covered: float) -> str:
    """"ok" when there's enough for a fair number, otherwise why not."""
    enough = with_enough_trips(months)
    if not any(m.cells for m in months):
        return "no data"
    if covered < MIN_COVERAGE:
        return "too little covered"
    if len(enough) < MIN_MONTHS:
        return "too early"
    return "ok"
