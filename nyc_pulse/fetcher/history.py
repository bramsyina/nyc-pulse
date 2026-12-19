"""Turn live predictions into history: real arrivals, gaps, hourly summaries.

1. Settled arrivals. While a train is on its way, the feed keeps updating its
   predicted arrival at every stop ahead. When the train leaves a stop, that
   stop drops out of the feed. The last prediction we saw is then our best
   estimate of when the train really arrived: a "settled" arrival.
   We also remember the latest settled arrival per line and platform
   (last_trains), for "no trains for 22 min".
2. Headways. For each line and platform we sort the settled arrivals by time;
   the gap between two neighbours is how long riders waited. A gap only
   counts if we fetched that feed without a break the whole time: if the
   fetcher was off for an hour, a "60 minute gap" would be our outage, not
   the subway's.
3. Hourly summary. Per line, direction and hour: how many trains, the median
   gap and the 90th-percentile gap (the "bad" waits).
4. Cleanup. Raw rows are deleted after a few days so the database stays small.
"""

import statistics
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from nyc_pulse import thresholds
from nyc_pulse.db import (
    Alert,
    FetchRun,
    Headway,
    HourlyGap,
    LastTrain,
    ServiceAlert,
    StopArrival,
    Trip,
    latest_ok_runs,
)
from nyc_pulse.fetcher.store import upsert
from nyc_pulse.timeutil import floor_hour, hour_of_week

# We (re)write gaps for arrivals in the last WRITE_WINDOW. The extra CONTEXT
# before it is only read, so the first train in the window still has a
# "train before" to measure its gap against.
WRITE_WINDOW = timedelta(hours=1)
CONTEXT = timedelta(hours=1)

# update_last_trains looks this far back. It runs every minute, so this only
# needs to cover a few cycles (and a short hiccup of the fetcher).
LAST_TRAIN_WINDOW = timedelta(minutes=15)


@dataclass
class SettledArrival:
    feed_id: str
    trip_uid: str
    stop_id: str
    station_id: str
    line: str
    direction: str | None
    arrived_at: datetime


def settled_arrivals(session: Session, since: datetime, now: datetime) -> list[SettledArrival]:
    """Arrivals between since and now that have dropped out of the feed."""
    newest_run = latest_ok_runs(session)
    rows = session.execute(
        select(StopArrival, Trip.feed_id)
        .join(Trip, Trip.uid == StopArrival.trip_uid)
        .where(StopArrival.arrival_time >= since, StopArrival.arrival_time < now)
    )
    settled = []
    for arrival, feed_id in rows:
        run = newest_run.get(feed_id)
        if run is None or arrival.last_seen_run_id == run.id:
            continue  # still in the newest feed: the train hasn't left yet
        if arrival.arrival_time > arrival.last_seen_at + thresholds.SETTLE_TOLERANCE:
            continue  # vanished long before it was due: cancelled, not arrived
        if arrival.arrival_time < arrival.last_seen_at - thresholds.MAX_DWELL:
            continue  # a stale time the feed never updated
        settled.append(
            SettledArrival(
                feed_id=feed_id,
                trip_uid=arrival.trip_uid,
                stop_id=arrival.stop_id,
                station_id=arrival.station_id,
                line=arrival.line,
                direction=arrival.direction,
                arrived_at=arrival.arrival_time,
            )
        )
    return settled


def update_last_trains(session: Session, now: datetime) -> None:
    """Remember when each line last arrived at each platform. Runs every cycle."""
    latest = {}
    for arrival in settled_arrivals(session, now - LAST_TRAIN_WINDOW, now):
        key = (arrival.line, arrival.stop_id)
        if arrival.direction and (key not in latest or arrival.arrived_at > latest[key]["arrived_at"]):
            latest[key] = {
                "line": arrival.line,
                "stop_id": arrival.stop_id,
                "direction": arrival.direction,
                "arrived_at": arrival.arrived_at,
            }
    upsert(session, LastTrain, list(latest.values()), key=["line", "stop_id"])
    session.commit()


def watched_periods(fetch_times: list[datetime]) -> list[tuple[datetime, datetime]]:
    """Turn the times we fetched a feed into unbroken periods of watching.

    Fetches less than MAX_FETCH_GAP apart belong to the same period; a longer
    pause (fetcher off, feed down) starts a new one.
    """
    periods = []
    for moment in sorted(fetch_times):
        if periods and moment - periods[-1][1] <= thresholds.MAX_FETCH_GAP:
            periods[-1] = (periods[-1][0], moment)
        else:
            periods.append((moment, moment))
    return periods


def watched_throughout(periods, start: datetime, end: datetime) -> bool:
    """Did one unbroken watching period cover everything from start to end?

    A train can arrive a little before the first fetch that sees it leave, or a
    little after the last fetch that saw it coming, hence the tolerance.
    """
    slack = thresholds.SETTLE_TOLERANCE
    return any(first - slack <= start and end <= last + slack for first, last in periods)


def gaps_between(arrivals: list[SettledArrival], periods_by_feed: dict) -> list[tuple[SettledArrival, int]]:
    """Pair every arrival with the seconds since the previous train of its line
    at the same platform. The first train at each platform has no gap, and
    neither does a train whose gap spans a pause in our fetching."""
    by_platform = defaultdict(list)
    for arrival in arrivals:
        by_platform[(arrival.line, arrival.stop_id)].append(arrival)

    result = []
    for platform_arrivals in by_platform.values():
        platform_arrivals.sort(key=lambda a: a.arrived_at)
        previous = None
        for arrival in platform_arrivals:
            if previous is not None:
                gap = arrival.arrived_at - previous.arrived_at
                if gap < thresholds.MIN_REAL_GAP:
                    continue  # the same train listed twice; keep the first
                periods = periods_by_feed.get(arrival.feed_id, [])
                if watched_throughout(periods, previous.arrived_at, arrival.arrived_at):
                    result.append((arrival, int(gap.total_seconds())))
            previous = arrival
    return result


def update_headways(session: Session, now: datetime) -> int:
    """Compute gaps for recently settled arrivals and store them. Returns how many."""
    since = now - WRITE_WINDOW - CONTEXT
    arrivals = settled_arrivals(session, since, now)
    periods_by_feed = watched_periods_by_feed(session, since - thresholds.SETTLE_TOLERANCE)
    write_from = now - WRITE_WINDOW
    rows = [
        {
            "trip_uid": arrival.trip_uid,
            "stop_id": arrival.stop_id,
            "station_id": arrival.station_id,
            "line": arrival.line,
            "direction": arrival.direction,
            "arrived_at": arrival.arrived_at,
            "gap_seconds": gap,
        }
        for arrival, gap in gaps_between(arrivals, periods_by_feed)
        if arrival.arrived_at >= write_from
    ]
    upsert(session, Headway, rows, key=["trip_uid", "stop_id"])
    session.commit()
    return len(rows)


def watched_periods_by_feed(session: Session, since: datetime) -> dict[str, list]:
    fetch_times = defaultdict(list)
    rows = session.execute(
        select(FetchRun.feed_id, FetchRun.fetched_at).where(FetchRun.ok, FetchRun.fetched_at >= since)
    )
    for feed_id, fetched_at in rows:
        fetch_times[feed_id].append(fetched_at)
    return {feed_id: watched_periods(times) for feed_id, times in fetch_times.items()}


def percentile_90(values: list[float]) -> float:
    if len(values) < 2:
        return float(values[0])
    return statistics.quantiles(values, n=10, method="inclusive")[-1]


def update_hourly_summary(session: Session, now: datetime, hours_back: int = 2) -> int:
    """Recompute the summary for the last few hours (the current one is partial)."""
    first_hour = floor_hour(now - timedelta(hours=hours_back))
    rows = session.execute(
        select(Headway.line, Headway.direction, Headway.arrived_at, Headway.gap_seconds, Headway.trip_uid).where(
            Headway.arrived_at >= first_hour, Headway.direction.is_not(None)
        )
    )
    groups = defaultdict(lambda: {"gaps": [], "trips": set()})
    for line, direction, arrived_at, gap_seconds, trip_uid in rows:
        group = groups[(line, direction, floor_hour(arrived_at))]
        group["gaps"].append(gap_seconds)
        group["trips"].add(trip_uid)

    summaries = [
        {
            "line": line,
            "direction": direction,
            "hour_start": hour_start,
            "hour_of_week": hour_of_week(hour_start),
            "train_count": len(group["trips"]),
            "median_gap_seconds": float(statistics.median(group["gaps"])),
            "p90_gap_seconds": float(percentile_90(group["gaps"])),
        }
        for (line, direction, hour_start), group in groups.items()
    ]
    upsert(session, HourlyGap, summaries, key=["line", "direction", "hour_start"])
    session.commit()
    return len(summaries)


def delete_old_data(session: Session, now: datetime) -> int:
    """Delete raw rows older than RAW_KEEP_DAYS and headways older than
    HEADWAY_KEEP_DAYS. Returns the number of rows deleted."""
    raw_cutoff = now - timedelta(days=thresholds.RAW_KEEP_DAYS)
    headway_cutoff = now - timedelta(days=thresholds.HEADWAY_KEEP_DAYS)
    statements = [
        # Children before parents, so no foreign key points at a deleted row.
        delete(StopArrival).where(StopArrival.last_seen_at < raw_cutoff),
        delete(Alert).where(Alert.last_seen_at < raw_cutoff),
        delete(Trip).where(Trip.last_seen_at < raw_cutoff),
        delete(ServiceAlert).where(ServiceAlert.last_seen_at < raw_cutoff),  # lines/periods cascade
        delete(FetchRun).where(FetchRun.fetched_at < raw_cutoff),
        delete(Headway).where(Headway.arrived_at < headway_cutoff),
    ]
    deleted = sum(session.execute(statement).rowcount for statement in statements)
    session.commit()
    return deleted
