"""The fetcher loop: every 60 seconds, read all 8 subway feeds and store them.

Run it with:  python -m nyc_pulse.fetcher          (keeps running)
              python -m nyc_pulse.fetcher --once   (one cycle, then stop)

If one feed is down, we log it, store a failed fetch run, and carry on with
the others. The next cycle simply tries again.
"""

import argparse
import logging
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone

import requests

from nyc_pulse.config import NEW_YORK
from nyc_pulse.db import make_engine, make_session_factory
from nyc_pulse.fetcher.parse import parse_feed
from nyc_pulse.fetcher.store import record_failed_run, save_feed
from nyc_pulse.lines import FEEDS

CYCLE_SECONDS = 60
REQUEST_TIMEOUT_SECONDS = 15
USER_AGENT = "nyc-pulse/0.1 (student portfolio project)"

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


def main() -> None:
    parser = argparse.ArgumentParser(description="Fetch live subway data every 60 seconds.")
    parser.add_argument("--once", action="store_true", help="run one cycle and stop")
    args = parser.parse_args()

    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(levelname)s %(message)s")
    session_factory = make_session_factory(make_engine())

    print(f"Fetching {len(FEEDS)} subway feeds every {CYCLE_SECONDS} s. Press Ctrl+C to stop.", flush=True)
    try:
        while True:
            started = time.monotonic()
            try:
                result = run_cycle(session_factory)
                print(summary_line(result, time.monotonic() - started, datetime.now(timezone.utc)), flush=True)
            except Exception:
                # e.g. the database itself is unreachable: log it, try next cycle
                log.exception("cycle failed, retrying in %s s", CYCLE_SECONDS)
            if args.once:
                break
            # Sleep for the rest of the minute, so a slow cycle doesn't make us drift.
            time.sleep(max(0.0, CYCLE_SECONDS - (time.monotonic() - started)))
    except KeyboardInterrupt:
        print("Stopped.")


if __name__ == "__main__":
    main()
