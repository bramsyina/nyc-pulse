"""The fetcher loop: every 60 seconds, read all 8 subway feeds and store them.
Slower jobs run on their own timers inside the same loop:

    last trains every cycle   when each line last reached each platform
    alerts     every 2 min    MTA service alerts
    gaps       every 5 min    settled arrivals -> headways -> hourly summary
    schedule   every 6 hours  re-download the timetable, but only if it's a week old
    bikes      every cycle    Citi Bike station status (never sooner than its ttl)
    bike stations every hour  Citi Bike station places, only if they changed
    radar      every 4 min    NOAA MRMS rain and snow around the city
    forecast   every 30 min   National Weather Service hourly forecast, 6 areas
    events     every 30 min   what's on: each source at most every 6 hours, old ones out
    corridors  every cycle    once a day: new official bus speeds? then 2 small requests a minute
    cleanup    every hour     delete raw data older than a few days

Live buses run on a thread of their own (see buses.py): positions every 30 seconds,
arrival times only while someone is using the map. Our own corridor speeds come from there.

Run it with:  python -m nyc_pulse.fetcher          (keeps running)
              python -m nyc_pulse.fetcher --once   (every job once, then stop)

If one feed or job fails, we log it and carry on with the others. The next
cycle simply tries again.
"""

import argparse
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

import requests
from sqlalchemy.orm import Session

from nyc_pulse.config import NEW_YORK, USER_AGENT
from nyc_pulse.db import make_engine, make_session_factory
from nyc_pulse.fetcher.bikes import delete_old_bike_data, fetch_bike_status, refresh_stations
from nyc_pulse.fetcher.buses import start_bus_worker
from nyc_pulse.fetcher.corridors import NewMonths, OwnSpeeds, delete_old_corridor_speeds
from nyc_pulse.fetcher.events import refresh_events
from nyc_pulse.fetcher.history import delete_old_data, update_headways, update_hourly_summary, update_last_trains
from nyc_pulse.fetcher.parse import parse_feed
from nyc_pulse.fetcher.schedule import refresh_schedule
from nyc_pulse.fetcher.service_alerts import fetch_service_alerts
from nyc_pulse.fetcher.store import record_failed_run, save_feed
from nyc_pulse.fetcher.weather import fetch_forecasts, fetch_radar
from nyc_pulse.lines import FEEDS
from nyc_pulse.migrate import upgrade_database
from nyc_pulse.redact import RedactingFormatter, redact

CYCLE_SECONDS = 60
REQUEST_TIMEOUT_SECONDS = 15

log = logging.getLogger("nyc_pulse.fetcher")


def download_feed(url: str) -> bytes:
    """Download one feed. Raises on network errors and non-200 answers."""
    response = requests.get(url, timeout=REQUEST_TIMEOUT_SECONDS, headers={"User-Agent": USER_AGENT})
    response.raise_for_status()
    return response.content


@dataclass
class CycleResult:
    feeds_ok: int = 0
    trips: int = 0
    arrivals: int = 0
    alerts: int = 0
    failures: dict[str, str] = field(default_factory=dict)  # feed id -> short error


def run_cycle(session_factory, download=download_feed, now=None) -> CycleResult:
    """Fetch, parse and store every feed once. Never raises for a bad feed."""
    result = CycleResult()
    for feed_id, url in FEEDS.items():
        fetched_at = now or datetime.now(timezone.utc)
        with session_factory() as session:
            try:
                parsed = parse_feed(feed_id, download(url))
                save_feed(session, parsed, fetched_at)
            except Exception as error:  # one broken feed must not stop the others
                session.rollback()
                message = f"{type(error).__name__}: {error}"
                log.warning("feed %s failed: %s", feed_id, message)
                record_failed_run(session, feed_id, fetched_at, message)
                result.failures[feed_id] = type(error).__name__
                continue
        result.feeds_ok += 1
        result.trips += len(parsed.trips)
        result.arrivals += len(parsed.arrivals)
        result.alerts += len(parsed.alerts)
    return result


def summary_line(result: CycleResult, seconds: float, now: datetime) -> str:
    """The one short line we print per cycle, in New York time."""
    clock = now.astimezone(NEW_YORK).strftime("%H:%M:%S")
    line = (
        f"{clock} NY | {result.feeds_ok}/{len(FEEDS)} feeds ok | {result.trips} trips | "
        f"{result.arrivals} arrivals | {result.alerts} delay alerts | {seconds:.1f}s"
    )
    if result.failures:
        failed = ", ".join(f"{feed} ({error})" for feed, error in result.failures.items())
        line += f" | failed: {failed}"
    return line


@dataclass
class Job:
    """Something the fetcher does every so often. action returns a short note
    for the log line, or None when there's nothing worth saying."""

    name: str
    every: timedelta
    action: Callable[[Session, datetime], str | None]
    next_due: float = 0.0  # time.monotonic() value; 0 means "run right away"


def update_gaps(session: Session, now: datetime) -> str:
    headways = update_headways(session, now)
    update_hourly_summary(session, now)
    return f"gaps +{headways}"


def clean_up(session: Session, now: datetime) -> str | None:
    deleted = delete_old_data(session, now) + delete_old_bike_data(session, now) + delete_old_corridor_speeds(session, now)
    return f"cleaned {deleted} old rows" if deleted else None


def default_jobs() -> list[Job]:
    return [
        Job("last trains", timedelta(0), update_last_trains),  # every cycle
        Job("alerts", timedelta(minutes=2), fetch_service_alerts),
        Job("gaps", timedelta(minutes=5), update_gaps),
        Job("schedule", timedelta(hours=6), refresh_schedule),
        Job("bike stations", timedelta(hours=1), refresh_stations),
        Job("bikes", timedelta(0), fetch_bike_status),  # paced by the feed's own ttl
        Job("radar", timedelta(minutes=4), fetch_radar),
        Job("forecast", timedelta(minutes=30), fetch_forecasts),
        Job("events", timedelta(minutes=30), refresh_events),
        Job("corridors", timedelta(0), NewMonths()),
        Job("cleanup", timedelta(hours=1), clean_up),
    ]


def run_due_jobs(session_factory, jobs: list[Job], now: datetime, clock=time.monotonic) -> list[str]:
    """Run every job whose timer is up. A failing job never stops the others."""
    notes = []
    for job in jobs:
        if clock() < job.next_due:
            continue
        job.next_due = clock() + job.every.total_seconds()
        with session_factory() as session:
            try:
                note = job.action(session, now)
            except Exception as error:
                session.rollback()
                log.warning("job %s failed: %s: %s", job.name, type(error).__name__, error)
                note = f"{job.name} failed ({type(error).__name__})"
        if note:
            notes.append(note)
    return notes


def main() -> None:
    parser = argparse.ArgumentParser(description="Fetch live subway data every 60 seconds.")
    parser.add_argument("--once", action="store_true", help="run every job once and stop")
    args = parser.parse_args()

    handler = logging.StreamHandler()
    handler.setFormatter(RedactingFormatter("%(asctime)s %(levelname)s %(message)s"))
    logging.basicConfig(level=logging.WARNING, handlers=[handler])
    upgrade_database()  # create or update the tables first; does nothing if they're current
    session_factory = make_session_factory(make_engine())
    jobs = default_jobs()

    print(f"Fetching {len(FEEDS)} subway feeds every {CYCLE_SECONDS} s. Press Ctrl+C to stop.", flush=True)
    bus_worker, stop_buses = start_bus_worker(session_factory, on_steps=OwnSpeeds(), once=args.once)
    if bus_worker is None:
        print("No MTA_BUS_API_KEY in .env, so no live buses.", flush=True)
    try:
        while True:
            started = time.monotonic()
            try:
                result = run_cycle(session_factory)
                notes = run_due_jobs(session_factory, jobs, datetime.now(timezone.utc))
                line = summary_line(result, time.monotonic() - started, datetime.now(timezone.utc))
                if bus_worker:
                    notes.append(bus_worker.note)
                print(redact(" | ".join([line, *notes])), flush=True)
            except Exception:
                # e.g. the database itself is unreachable: log it, try next cycle
                log.exception("cycle failed, retrying in %s s", CYCLE_SECONDS)
            if args.once:
                break
            # Sleep for the rest of the minute, so a slow cycle doesn't make us drift.
            time.sleep(max(0.0, CYCLE_SECONDS - (time.monotonic() - started)))
    except KeyboardInterrupt:
        stop_buses.set()
        print("Stopped.")


if __name__ == "__main__":
    main()
