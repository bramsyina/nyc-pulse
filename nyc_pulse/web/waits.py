""""No trains for 22 min": the wait since the last train, per line and direction.

Gaps (web/gaps.py) are measured when the next train arrives. A suspended or
stuck line has no next train, so it would show "not enough data". This module
looks at the other side: how long riders have been waiting *right now*.

How it works, for one line and direction:
1. The fetcher keeps, for every platform, when the line last arrived there
   (the last_trains table).
2. For every platform the line served in the last few hours, the wait is
   "now minus that last train". We take the median over the platforms, so a
   branch or one skipped station can't trigger it; half the line has to wait.
3. The clock only starts when we could see: not before the fetcher started
   watching the feed, and not before the timetable's service started.
4. It's flagged when the wait is at least NO_TRAIN_FACTOR x the normal gap and
   at least NO_TRAIN_MIN_WAIT. Never at night, never when the timetable says
   the line isn't running, and not in its first or last hour of service.
"""

import statistics
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from nyc_pulse import thresholds
from nyc_pulse.config import NEW_YORK
from nyc_pulse.db import LastTrain, ScheduledGap, Trip
from nyc_pulse.fetcher.history import watched_periods_by_feed
from nyc_pulse.lines import LINES_BY_ID
from nyc_pulse.timeutil import floor_hour, hour_of_week

HOURS_BACK = 24  # how far back we look for the start of today's service


@dataclass
class DirectionWait:
    line: str
    direction: str  # "N" or "S", as in the MTA feed
    toward: str | None  # where the trains go, e.g. "Inwood-207 St"
    wait: timedelta  # median wait since the last train over the line's platforms
    normal_seconds: float  # the timetable's gap now
    limit: timedelta  # waits this long or longer are flagged
    too_long: bool

    @property
    def minutes(self) -> int:
        return round(self.wait.total_seconds() / 60)


def wait_limit(normal_seconds: float) -> timedelta:
    """How long a wait has to be before we flag it."""
    return max(timedelta(seconds=thresholds.NO_TRAIN_FACTOR * normal_seconds), thresholds.NO_TRAIN_MIN_WAIT)


def is_night(now: datetime) -> bool:
    return now.astimezone(NEW_YORK).hour in thresholds.NIGHT_HOURS


def median_wait(last_trains: list[datetime], counting_from: datetime, now: datetime) -> timedelta:
    """The median over platforms of "now minus the last train there".

    A wait never counts from before counting_from, the moment we could first
    have seen a train. With no platforms at all (nothing ran in the lookback),
    the whole time since counting_from is the wait.
    """
    if not last_trains:
        return max(now - counting_from, timedelta(0))
    waits = [now - max(last, counting_from) for last in last_trains]
    return max(statistics.median(waits), timedelta(0))


def service_hours(scheduled: set[int], now: datetime) -> tuple[bool, datetime | None]:
    """Is this a normal running hour, and since when has service been running?

    scheduled holds the hours of the week in which the timetable has trains.
    "Normal running hour" means the timetable has trains this hour, the hour
    before and the hour after: in the first hour trains are still spreading
    out over the line, in the last one they're winding down.
    """
    this_hour = floor_hour(now)

    def runs(hour: datetime) -> bool:
        return hour_of_week(hour) in scheduled

    if not (runs(this_hour) and runs(this_hour - timedelta(hours=1)) and runs(this_hour + timedelta(hours=1))):
        return False, None
    start = this_hour
    for _ in range(HOURS_BACK):
        if not runs(start - timedelta(hours=1)):
            break
        start -= timedelta(hours=1)
    return True, start


def line_waits(session: Session, now: datetime) -> dict[str, list[DirectionWait]]:
    """The wait since the last train for every line and direction the
    timetable says is running now. Lines that aren't running are left out."""
    hours = {hour_of_week(floor_hour(now) + timedelta(hours=h)) for h in range(-HOURS_BACK, 2)}
    scheduled = defaultdict(set)  # (line, direction) -> hours of the week with trains
    normal_now = {}
    current_how = hour_of_week(now)
    for line, direction, how, seconds in session.execute(
        select(ScheduledGap.line, ScheduledGap.direction, ScheduledGap.hour_of_week, ScheduledGap.gap_seconds).where(
            ScheduledGap.hour_of_week.in_(hours)
        )
    ):
        scheduled[(line, direction)].add(how)
        if how == current_how:
            normal_now[(line, direction)] = seconds

    # When did we start watching each feed without a break? Only feeds we're
    # watching right now count: without live data we can't say anything.
    watch_start = {}
    for feed, periods in watched_periods_by_feed(session, now - thresholds.PLATFORM_LOOKBACK).items():
        first, last = periods[-1]
        if now - last <= thresholds.MAX_FETCH_GAP:
            watch_start[feed] = first

    last_trains = defaultdict(list)
    for line, direction, arrived_at in session.execute(
        select(LastTrain.line, LastTrain.direction, LastTrain.arrived_at).where(
            LastTrain.arrived_at >= now - thresholds.PLATFORM_LOOKBACK
        )
    ):
        last_trains[(line, direction)].append(arrived_at)

    destinations = _destinations(session, now)
    night = is_night(now)
    result = defaultdict(list)
    for (line, direction), normal in sorted(normal_now.items()):
        info = LINES_BY_ID.get(line)
        if info is None or info.feed not in watch_start:
            continue
        running, service_start = service_hours(scheduled[(line, direction)], now)
        if not running:
            continue
        counting_from = max(watch_start[info.feed], service_start)
        wait = median_wait(last_trains[(line, direction)], counting_from, now)
        limit = wait_limit(normal)
        result[line].append(
            DirectionWait(
                line=line,
                direction=direction,
                toward=destinations.get((line, direction)),
                wait=wait,
                normal_seconds=normal,
                limit=limit,
                too_long=wait >= limit and not night,
            )
        )
    return dict(result)


def _destinations(session: Session, now: datetime) -> dict[tuple[str, str], str]:
    """The most common destination per line and direction over the last hours."""
    counts = defaultdict(Counter)
    for line, direction, headsign in session.execute(
        select(Trip.line, Trip.direction, Trip.headsign).where(
            Trip.last_seen_at >= now - thresholds.PLATFORM_LOOKBACK, Trip.headsign.is_not(None)
        )
    ):
        counts[(line, direction)][headsign] += 1
    return {key: counter.most_common(1)[0][0] for key, counter in counts.items()}
