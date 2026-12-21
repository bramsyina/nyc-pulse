"""Where every live train is right now, for the map's mini trains.

The MTA feed doesn't say where a train *is*, only when it should reach each of
its next stations. So for every running train we work out:

- its next station: the first one still listed in the feed, and when it gets there;
- the station before that: the last one it passed (the fetcher keeps those
  rows after they drop out of the feed), or else the usual previous station
  from the timetable;
- when it left that station: the scheduled running time between the two,
  counted back from the predicted arrival.

The browser then slides the train along that piece of track between those two
times. These are estimates: nobody publishes where a train is between stations.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from nyc_pulse.db import StopArrival, Trip
from nyc_pulse.web.queries import fresh_runs

DWELL = timedelta(seconds=20)  # a train stands this long at a station before leaving
MIN_RUN = timedelta(seconds=20)  # never squeeze a run between stations below this
DEFAULT_RUN = timedelta(seconds=120)  # when the timetable has no time for a pair
LOOKBACK = timedelta(minutes=30)  # older passed stations don't matter for "where is it now"


@dataclass(frozen=True)
class Call:
    """A train's (predicted or past) arrival at one station."""

    station: str
    at: datetime
    current: bool  # still in the latest feed, so not passed yet


@dataclass(frozen=True)
class TrainPosition:
    id: str
    line: str
    direction: str | None
    from_station: str | None  # None: we only know where it's heading
    to_station: str
    departs: datetime  # leaves from_station (estimate)
    arrives: datetime  # reaches to_station (MTA prediction)


class Routing:
    """The timetable knowledge the map data job stored: stop order per
    pattern, usual previous stations, running times and which pairs of
    stations have a drawn piece of track between them."""

    def __init__(self, routing: dict, segment_keys: set[tuple[str, str]]):
        self.patterns = routing.get("patterns", {})
        self.previous = routing.get("previous", {})
        self.seconds = routing.get("seconds", {})
        self.tracks = segment_keys

    def has_track(self, a: str, b: str) -> bool:
        return (a, b) in self.tracks or (b, a) in self.tracks

    def previous_station(self, trip_id: str, line: str, direction: str | None, station: str) -> str | None:
        # A live trip id ends in its stop pattern, e.g. "054600_A..S58R" -> "A..S58R".
        pattern = self.patterns.get(trip_id.split("_", 1)[-1])
        if pattern and station in pattern:
            index = pattern.index(station)
            if index > 0:
                return pattern[index - 1]
        return self.previous.get(f"{line}:{direction}:{station}")

    def run_time(self, a: str, b: str) -> timedelta:
        seconds = self.seconds.get(f"{a}>{b}") or self.seconds.get(f"{b}>{a}")
        return timedelta(seconds=seconds) if seconds else DEFAULT_RUN


def place_train(uid: str, trip_id: str, line: str, direction: str | None, calls: list[Call],
                routing: Routing) -> TrainPosition | None:
    """Work out one train's position from its calls (see the module docstring)."""
    upcoming = sorted((c for c in calls if c.current), key=lambda c: c.at)
    if not upcoming:
        return None
    target = upcoming[0]

    passed = [c for c in calls if not c.current and c.at <= target.at and c.station != target.station]
    last = max(passed, key=lambda c: c.at) if passed else None
    if last is not None and routing.has_track(last.station, target.station):
        origin = last.station
    else:
        last = None  # too long ago, or the fetcher missed stations in between
        origin = routing.previous_station(trip_id, line, direction, target.station)
        if origin is not None and not routing.has_track(origin, target.station):
            origin = None

    if origin is None:
        return TrainPosition(uid, line, direction, None, target.station, target.at, target.at)

    departs = target.at - routing.run_time(origin, target.station)
    if last is not None and last.at + DWELL > departs:
        # It reached the last station late, so it left late too.
        departs = min(last.at + DWELL, target.at - MIN_RUN)
    return TrainPosition(uid, line, direction, origin, target.station, departs, target.at)


def train_positions(session: Session, now: datetime, routing: Routing) -> list[TrainPosition]:
    """Every running train in the latest feeds, placed between two stations."""
    run_ids = [run.id for run in fresh_runs(session, now).values()]
    rows = session.execute(
        select(
            Trip.uid, Trip.trip_id, Trip.line, Trip.direction, Trip.last_seen_run_id,
            StopArrival.station_id, StopArrival.arrival_time, StopArrival.last_seen_run_id,
        )
        .join(StopArrival, StopArrival.trip_uid == Trip.uid)
        .where(Trip.last_seen_run_id.in_(run_ids), Trip.underway, StopArrival.arrival_time >= now - LOOKBACK)
    )
    trips, calls = {}, {}
    for uid, trip_id, line, direction, trip_run, station, at, arrival_run in rows:
        trips[uid] = (trip_id, line, direction)
        calls.setdefault(uid, []).append(Call(station, at, current=arrival_run == trip_run))

    positions = (place_train(uid, *trips[uid], calls[uid], routing) for uid in sorted(trips))
    return [p for p in positions if p is not None]
