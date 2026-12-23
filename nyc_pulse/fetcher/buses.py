"""Live buses: MTA Bus Time, on its own thread so slow subway feeds never hold it up.

    positions   every 30 seconds
    times       every 60 seconds, but only while someone has used the map in the last
                10 minutes (the website leaves a note, see web/map_used.py)
    timetable   checked weekly, downloaded only when MTA published a new one

When MTA says no or asks us to slow down, we wait longer and longer (Backoff). The map
then shows by itself that the buses aren't live.

The key travels inside the address, and libraries love to put addresses in their error
texts. So errors here carry only a status code or the kind of error, never the address.
"""

import json
import logging
import os
import tempfile
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path as File

import requests
from sqlalchemy import delete, func, insert, select
from sqlalchemy.orm import Session

from nyc_pulse.buses import feed, timetable
from nyc_pulse.buses.cells import STOP_ZOOM, cell_name
from nyc_pulse.buses.paths import Path, pack, pack_stops, unpack, unpack_stops
from nyc_pulse.buses.tracking import Tracked, draw_limit, follow, trip_mark
from nyc_pulse.config import USER_AGENT
from nyc_pulse.db import BusPattern, BusStop, BusTrip, SourceData
from nyc_pulse.fetcher.polite import source
from nyc_pulse.fetcher.store import upsert

FEED_URL = "https://gtfsrt.prod.obanyc.com/{}"
TIMEOUT_SECONDS = 20
TICK_SECONDS = 5
POSITIONS_EVERY = timedelta(seconds=30)
TIMES_EVERY = timedelta(seconds=60)
MAP_USED_WITHIN = timedelta(minutes=10)
TIMETABLE_EVERY = timedelta(days=7)
# Raise this when read_timetable keeps something new: every server then reads the timetable
# again right away, instead of waiting for MTA's next one. 2: timing points are marked.
READING = 2
FORGET_AFTER_S = 5 * 60  # a bus we haven't heard from for this long is gone

LIVE, TIMES, TIMETABLE, MAP_USED = "bus_live", "bus_times", "bus_timetable", "map_used"  # rows in source_data

log = logging.getLogger("nyc_pulse.fetcher.buses")


class FeedError(Exception):
    """A failed request, described without the address (which holds the key)."""

    def __init__(self, reason: str, status: int | None = None, retry_after: int = 0):
        super().__init__(reason)
        self.status = status
        self.retry_after = retry_after


def _seconds(text: str | None) -> int:
    return int(text) if text and text.strip().isdigit() else 0


def ask(name: str, key: str) -> bytes:
    """Download one feed. Any problem becomes a FeedError that can't contain the key."""
    try:
        response = requests.get(FEED_URL.format(name), params={"key": key}, timeout=TIMEOUT_SECONDS, headers={"User-Agent": USER_AGENT})
        status, content, retry_after = response.status_code, response.content, response.headers.get("Retry-After")
    except requests.RequestException as error:
        raise FeedError(type(error).__name__) from None  # "from None": the original error holds the address
    if status != 200:
        raise FeedError(f"answered {status}", status, _seconds(retry_after))
    return content


@dataclass
class Backoff:
    """How long to leave MTA alone after a problem. Every next failure doubles the wait."""

    failures: int = 0
    until: datetime | None = None

    def ready(self, now: datetime) -> bool:
        return self.until is None or now >= self.until

    def worked(self) -> None:
        self.failures, self.until = 0, None

    def failed(self, error: Exception, now: datetime) -> int:
        """Returns the seconds we'll wait."""
        status = getattr(error, "status", None)
        if status in (401, 403):  # no: our key isn't accepted (any more)
            first, longest = 600, 3600
        elif status in (429, 503):  # slow down
            first, longest = 60, 1800
        else:  # a hiccup
            first, longest = 30, 600
        wait = max(min(first * 2**self.failures, longest), min(getattr(error, "retry_after", 0), 6 * 3600))
        self.failures += 1
        self.until = now + timedelta(seconds=wait)
        return wait


# --- the timetable --------------------------------------------------------------------


def published_versions() -> dict[str, str]:
    """What MTA has online now: file -> its fingerprint."""
    versions = {}
    for name in timetable.FILES:
        response = requests.head(timetable.URL.format(name), timeout=TIMEOUT_SECONDS, headers={"User-Agent": USER_AGENT})
        response.raise_for_status()
        versions[name] = response.headers.get("ETag") or response.headers.get("Last-Modified", "")
    return versions


def download_timetable(name: str, target: File) -> None:
    with requests.get(timetable.URL.format(name), timeout=120, stream=True, headers={"User-Agent": USER_AGENT}) as response:
        response.raise_for_status()
        with open(target, "wb") as file:
            for chunk in response.iter_content(chunk_size=1 << 16):
                file.write(chunk)


def save_patterns(session: Session, name: str, patterns: list) -> None:
    """Replace one file's paths and trip numbers. Ids are never used twice, so nobody can
    mistake an old path for a new one."""
    next_id = (session.scalar(select(func.max(BusPattern.id))) or 0) + 1
    old = select(BusPattern.id).where(BusPattern.feed == name)
    session.execute(delete(BusTrip).where(BusTrip.pattern_id.in_(old)))
    session.execute(delete(BusPattern).where(BusPattern.feed == name))
    rows, trips = [], {}
    for pattern_id, p in enumerate(patterns, start=next_id):
        rows.append({"id": pattern_id, "feed": name, "shape": p.shape[:40], "route": p.route, "direction": p.direction,
                     "headsign": p.headsign[:120], "meters": p.meters, "coords": pack(p.coords),
                     "stops": pack_stops(p.stops, p.timing_points)})
        trips.update(dict.fromkeys(p.trips, pattern_id))
    if rows:
        session.execute(insert(BusPattern), rows)
    if trips:
        upsert(session, BusTrip, [{"trip_id": trip, "pattern_id": pattern} for trip, pattern in trips.items()], key=["trip_id"])


def save_stops(session: Session, places: dict, routes: dict) -> int:
    session.execute(delete(BusStop))
    rows = [{"stop_id": stop, "name": places[stop][0][:120], "lon": places[stop][1], "lat": places[stop][2],
             "cell": cell_name(places[stop][1], places[stop][2], STOP_ZOOM), "routes": timetable.sorted_routes(routes[stop])}
            for stop in sorted(routes)]
    session.execute(insert(BusStop), rows)
    return len(rows)


def refresh_timetable(session: Session, now: datetime, versions=published_versions, download=download_timetable) -> str | None:
    """Once a week: is there a new timetable? Only then the six files are downloaded."""
    state = source(session, TIMETABLE)
    saved = json.loads(state.body) if state.body else {}
    if state.fetched_at and now - state.fetched_at < TIMETABLE_EVERY and saved.get("reading") == READING:
        return None
    online = {**versions(), "reading": READING}
    if saved == online:
        state.fetched_at = now
        session.commit()
        return None
    places, routes = {}, {}
    with tempfile.TemporaryDirectory() as folder:
        for name in timetable.FILES:  # one at a time, to stay small
            target = File(folder) / f"{name}.zip"
            download(name, target)
            patterns, stops = timetable.read_timetable(target)
            target.unlink()
            save_patterns(session, name, patterns)
            session.commit()
            places.update(stops)
            for stop, found in timetable.routes_by_stop(patterns).items():
                routes.setdefault(stop, set()).update(found)
    count = save_stops(session, places, routes)
    state = source(session, TIMETABLE)
    state.body, state.fetched_at, state.data_time = json.dumps(online), now, now
    session.commit()
    return f"bus timetable: {count} stops"


# --- following the buses -----------------------------------------------------------------


@dataclass
class Fleet:
    """Every bus we're following, and the paths they drive (loaded when first needed)."""

    buses: dict[str, Tracked] = field(default_factory=dict)
    paths: dict[int, Path] = field(default_factory=dict)
    trips: dict[str, int | None] = field(default_factory=dict)

    def forget_timetable(self) -> None:
        self.paths.clear()
        self.trips.clear()
        self.buses.clear()

    def load(self, session: Session, fixes: list[feed.BusFix]) -> None:
        """Look up the trips and paths we haven't seen before; drop the trips that ended."""
        wanted = {fix.trip for fix in fixes}
        self.trips = {trip: pattern for trip, pattern in self.trips.items() if trip in wanted}
        new = sorted(wanted - set(self.trips))
        for i in range(0, len(new), 500):
            rows = session.execute(select(BusTrip.trip_id, BusTrip.pattern_id).where(BusTrip.trip_id.in_(new[i : i + 500])))
            self.trips.update({trip: pattern for trip, pattern in rows})
        self.trips.update({trip: None for trip in new if trip not in self.trips})
        missing = sorted({p for p in self.trips.values() if p is not None} - set(self.paths))
        for i in range(0, len(missing), 500):
            for row in session.scalars(select(BusPattern).where(BusPattern.id.in_(missing[i : i + 500]))):
                self.paths[row.id] = Path(unpack(row.coords), unpack_stops(row.stops), row.meters)

    def update(self, fixes: list[feed.BusFix], now: int) -> list:
        """Move every bus to its new position. Returns the steps, for measuring speeds."""
        steps = []
        for fix in fixes:
            pattern = self.trips.get(fix.trip)
            tracked, step = follow(self.buses.get(fix.bus), fix, pattern, self.paths.get(pattern))
            self.buses[fix.bus] = tracked
            if step:
                steps.append(step)
        self.buses = {bus: t for bus, t in self.buses.items() if now - t.fix.at <= FORGET_AFTER_S}
        return steps

    def rows(self) -> list[list]:
        """What the website needs per bus (names: LIVE_FIELDS)."""
        rows = []
        for bus, t in sorted(self.buses.items()):
            path = self.paths.get(t.pattern)
            rows.append([bus, t.fix.route, t.pattern or 0, round(t.meters), round(t.speed, 1),
                         round(draw_limit(t, path)) if path else 0, t.fix.at, t.fix.next_stop, t.fix.bearing,
                         round(t.fix.lon, 5), round(t.fix.lat, 5), t.fix.seats, trip_mark(t.fix.trip)])
        return rows


LIVE_FIELDS = ["bus", "route", "pattern", "meters", "speed", "limit", "at", "next_stop", "bearing", "lon", "lat", "seats", "trip"]


class BusWorker:
    """The thread. tick() does whatever is due; tests call it by hand."""

    def __init__(self, session_factory, key: str, ask=ask, refresh_timetable=refresh_timetable, on_steps=None):
        self.session_factory = session_factory
        self.key = key
        self.ask = ask
        self.refresh_timetable = refresh_timetable
        self.on_steps = on_steps  # called with (session, steps, now): our own speed measurement
        self.fleet = Fleet()
        self.backoff = Backoff()
        self.next_positions = self.next_times = self.next_timetable = datetime.min.replace(tzinfo=timezone.utc)
        self.note = "buses: starting"

    def tick(self, now: datetime) -> None:
        with self.session_factory() as session:
            if now >= self.next_timetable:
                self._timetable(session, now)
            if not self.backoff.ready(now):
                return
            try:
                if now >= self.next_positions:
                    self.next_positions = now + POSITIONS_EVERY
                    self._positions(session, now)
                    self.backoff.worked()
                if now >= self.next_times and self._map_used(session, now):
                    self.next_times = now + TIMES_EVERY
                    self._times(session, now)
            except Exception as error:
                session.rollback()
                wait = self.backoff.failed(error, now)
                self.note = f"buses paused {wait} s ({error if isinstance(error, FeedError) else type(error).__name__})"
                log.warning("%s", self.note)

    def _timetable(self, session: Session, now: datetime) -> None:
        self.next_timetable = now + timedelta(hours=6)
        try:
            if self.refresh_timetable(session, now):
                self.fleet.forget_timetable()
        except Exception as error:
            session.rollback()
            self.next_timetable = now + timedelta(minutes=30)
            log.warning("bus timetable failed: %s", type(error).__name__)

    def _positions(self, session: Session, now: datetime) -> None:
        feed_time, fixes = feed.parse_positions(self.ask("vehiclePositions", self.key))
        self.fleet.load(session, fixes)
        steps = self.fleet.update(fixes, int(now.timestamp()))
        state = source(session, LIVE)
        state.fetched_at, state.data_time = now, datetime.fromtimestamp(feed_time, tz=timezone.utc)
        state.body = json.dumps({"buses": self.fleet.rows()}, separators=(",", ":"))
        session.commit()
        if self.on_steps:
            try:
                self.on_steps(session, steps, now)
            except Exception as error:  # a problem with measuring must not stop the live buses
                session.rollback()
                log.warning("measuring speeds failed: %s", type(error).__name__)
        self.note = f"buses {len(self.fleet.buses)}"

    def _times(self, session: Session, now: datetime) -> None:
        feed_time, rows = feed.parse_times(self.ask("tripUpdates", self.key), int(now.timestamp()))
        known = dict(session.execute(select(BusTrip.trip_id, BusTrip.pattern_id).where(BusTrip.trip_id.in_([r[1] for r in rows]))).all()) if rows else {}
        state = source(session, TIMES)
        state.fetched_at, state.data_time = now, datetime.fromtimestamp(feed_time, tz=timezone.utc)
        state.body = json.dumps([[bus, trip_mark(trip), route, known.get(trip, 0), times] for bus, trip, route, times in rows], separators=(",", ":"))
        session.commit()

    def _map_used(self, session: Session, now: datetime) -> bool:
        state = session.get(SourceData, MAP_USED)
        return state is not None and state.data_time is not None and now - state.data_time <= MAP_USED_WITHIN

    def run(self, stop: threading.Event) -> None:
        while not stop.is_set():
            started = time.monotonic()
            try:
                self.tick(datetime.now(timezone.utc))
            except Exception as error:  # the database is away, for example: try again later
                log.warning("buses failed: %s", type(error).__name__)
            stop.wait(max(0.5, TICK_SECONDS - (time.monotonic() - started)))


def start_bus_worker(session_factory, on_steps=None, once: bool = False) -> tuple[BusWorker | None, threading.Event]:
    """Start the thread, if there's a key. Without one there simply are no buses on the map.
    once: do everything a single time, here and now, without a thread."""
    stop = threading.Event()
    key = os.environ.get("MTA_BUS_API_KEY", "").strip()
    if not key:
        return None, stop
    worker = BusWorker(session_factory, key, on_steps=on_steps)
    if once:
        worker.tick(datetime.now(timezone.utc))
    else:
        threading.Thread(target=worker.run, args=(stop,), name="buses", daemon=True).start()
    return worker, stop
