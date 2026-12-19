"""Read what the board needs from the database. No network calls here.

"Current" means: seen by the newest successful fetch of its feed, and that
fetch is less than STALE_AFTER old. If the fetcher stops or a feed stays down,
its lines show "no data" instead of old predictions.
"""

import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from nyct_gtfs.gtfs_static_types import Stations
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from nyc_pulse.db import Alert, FetchRun, StopArrival, Trip, latest_ok_runs
from nyc_pulse.lines import LINES, LINES_BY_ID, Line
from nyc_pulse.web.alerts import ActiveAlert, active_alerts
from nyc_pulse.web.gaps import GapStatus, line_gap_statuses
from nyc_pulse.web.waits import DirectionWait, line_waits

STALE_AFTER = timedelta(minutes=3)
# Keep a train on the board for half a minute after its predicted arrival,
# because it's usually still in the station.
JUST_ARRIVED = timedelta(seconds=30)

# Station names come from the static stops.txt that ships with nyct-gtfs.
_stations = None


def station_name(station_id: str) -> str:
    global _stations
    if _stations is None:
        _stations = Stations()
    try:
        return _stations.get_station_name(station_id)
    except ValueError:
        return station_id


STATION_ID = re.compile(r"[A-Z0-9]{1,5}")  # e.g. "127", "A27", "R16"


def is_known_station(station_id: str) -> bool:
    """Only well-formed ids of real stations; anything else is refused."""
    if not STATION_ID.fullmatch(station_id):
        return False
    return station_name(station_id) != station_id


@dataclass
class LineStatus:
    line: Line
    running: int  # trains that have left their first station
    waiting: int  # trips about to start
    delayed: int  # trips with a delay alert
    has_data: bool
    gap: GapStatus | None = None  # recent gaps versus normal
    alerts: list[ActiveAlert] = field(default_factory=list)  # active service alerts
    waits: list[DirectionWait] = field(default_factory=list)  # wait since the last train, per direction

    @property
    def longest_wait(self) -> DirectionWait | None:
        """The direction that has waited too long, the worst one first; None if neither."""
        too_long = [wait for wait in self.waits if wait.too_long]
        return max(too_long, key=lambda wait: wait.wait) if too_long else None


@dataclass
class StationOption:
    id: str
    name: str
    lines: list[str]


@dataclass
class Arrival:
    line: Line
    headsign: str
    arrival_time: datetime  # UTC
    minutes: int
    delayed: bool


def fresh_runs(session: Session, now: datetime) -> dict[str, FetchRun]:
    """Like latest_ok_runs, but leaves out feeds that haven't updated lately."""
    return {feed: run for feed, run in latest_ok_runs(session).items() if now - run.fetched_at <= STALE_AFTER}


def line_statuses(session: Session, now: datetime) -> list[LineStatus]:
    runs = fresh_runs(session, now)
    run_ids = [run.id for run in runs.values()]

    trip_counts = session.execute(
        select(Trip.line, Trip.underway, func.count())
        .where(Trip.last_seen_run_id.in_(run_ids))
        .group_by(Trip.line, Trip.underway)
    )
    running, waiting = {}, {}
    for line_id, underway, count in trip_counts:
        (running if underway else waiting)[line_id] = count

    delayed = dict(
        session.execute(
            select(Alert.line, func.count()).where(Alert.last_seen_run_id.in_(run_ids)).group_by(Alert.line)
        ).all()
    )

    gaps = line_gap_statuses(session, now)
    alerts = active_alerts(session, now)
    waits = line_waits(session, now)

    return [
        LineStatus(
            line=line,
            running=running.get(line.route_id, 0),
            waiting=waiting.get(line.route_id, 0),
            delayed=delayed.get(line.route_id, 0),
            has_data=line.feed in runs,
            gap=gaps.get(line.route_id),
            alerts=[alert for alert in alerts if line.route_id in alert.lines],
            waits=waits.get(line.route_id, []),
        )
        for line in LINES
    ]


def stations_with_trains(session: Session, now: datetime) -> list[StationOption]:
    """Every station with at least one train on its way, for the dropdown."""
    run_ids = [run.id for run in fresh_runs(session, now).values()]
    rows = session.execute(
        select(StopArrival.station_id, StopArrival.line)
        .where(StopArrival.last_seen_run_id.in_(run_ids), StopArrival.arrival_time >= now)
        .distinct()
    )
    lines_by_station: dict[str, set[str]] = {}
    for station_id, line_id in rows:
        lines_by_station.setdefault(station_id, set()).add(line_id)

    line_order = {line.route_id: i for i, line in enumerate(LINES)}
    options = [
        StationOption(
            id=station_id,
            name=station_name(station_id),
            lines=sorted(lines, key=lambda line_id: line_order.get(line_id, 99)),
        )
        for station_id, lines in lines_by_station.items()
    ]
    return sorted(options, key=lambda option: (natural_key(option.name), option.lines))


def natural_key(name: str) -> list:
    """Sort '14 St' before '103 St' by comparing the numbers as numbers."""
    return [int(part) if part.isdigit() else part.lower() for part in re.split(r"(\d+)", name)]


def next_arrivals(session: Session, station_id: str, now: datetime, limit: int = 12) -> list[Arrival]:
    """The next trains at a station, soonest first."""
    run_ids = [run.id for run in fresh_runs(session, now).values()]
    rows = session.execute(
        select(StopArrival, Trip.headsign)
        .join(Trip, Trip.uid == StopArrival.trip_uid)
        .where(
            StopArrival.station_id == station_id,
            StopArrival.last_seen_run_id.in_(run_ids),
            StopArrival.arrival_time >= now - JUST_ARRIVED,
            # A train that ends here isn't one you can board.
            (Trip.final_station_id != station_id) | Trip.final_station_id.is_(None),
        )
        .order_by(StopArrival.arrival_time)
        .limit(limit)
    ).all()

    delayed_trips = set(session.scalars(select(Alert.trip_uid).where(Alert.last_seen_run_id.in_(run_ids))))

    arrivals = []
    for stop_arrival, headsign in rows:
        line = LINES_BY_ID.get(stop_arrival.line)
        if line is None:
            continue  # a route we don't know yet; better to skip than to guess
        seconds_away = (stop_arrival.arrival_time - now).total_seconds()
        arrivals.append(
            Arrival(
                line=line,
                headsign=headsign or "",
                arrival_time=stop_arrival.arrival_time,
                minutes=max(0, int(seconds_away // 60)),
                delayed=stop_arrival.trip_uid in delayed_trips,
            )
        )
    return arrivals


def last_update(session: Session) -> datetime | None:
    """When the fetcher last stored a successful feed."""
    return session.scalar(select(func.max(FetchRun.fetched_at)).where(FetchRun.ok))
