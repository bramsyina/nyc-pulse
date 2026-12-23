"""Database tables and connection, using SQLAlchemy.

SQLite in development, PostgreSQL online: only DATABASE_URL changes.

How "what is running now" works: every time the fetcher reads a feed it adds a
row to fetch_runs. Trips, stop arrivals and alerts are updated in place and
remember the id of the last run that saw them (last_seen_run_id). Something is
"current" when it was seen by the newest successful run of its feed. Rows that
drop out of the feed stay in the table for a few days: the last prediction
for a stop is roughly when the train really arrived (see fetcher/history.py).
"""

from datetime import datetime, timezone

from sqlalchemy import (
    Boolean,
    func,
    select,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    TypeDecorator,
    UniqueConstraint,
    create_engine,
    event,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker

from nyc_pulse.config import database_url, normalize_database_url


class UTCDateTime(TypeDecorator):
    """A datetime column that always holds UTC.

    SQLite has no time zone support and hands back "naive" datetimes. This type
    refuses naive datetimes on the way in (so we never store a local time by
    accident) and marks values as UTC on the way out.
    """

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError("Store only timezone-aware datetimes (UTC)")
        return value.astimezone(timezone.utc).replace(tzinfo=None) if dialect.name == "sqlite" else value

    def process_result_value(self, value, dialect):
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)


class Base(DeclarativeBase):
    pass


class FetchRun(Base):
    """One attempt to read one MTA feed. Failed attempts are kept too."""

    __tablename__ = "fetch_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    feed_id: Mapped[str] = mapped_column(String(20), index=True)
    fetched_at: Mapped[datetime] = mapped_column(UTCDateTime, index=True)
    feed_timestamp: Mapped[datetime | None] = mapped_column(UTCDateTime)  # when the MTA built the feed
    ok: Mapped[bool] = mapped_column(Boolean)
    error: Mapped[str | None] = mapped_column(Text)
    trip_count: Mapped[int] = mapped_column(Integer, default=0)
    arrival_count: Mapped[int] = mapped_column(Integer, default=0)


class Trip(Base):
    """One scheduled run of a train, e.g. the 09:12 southbound A."""

    __tablename__ = "trips"

    # Start date + MTA trip id, e.g. "20261219_054600_A..S". See parse.trip_uid.
    uid: Mapped[str] = mapped_column(String(80), primary_key=True)
    feed_id: Mapped[str] = mapped_column(String(20))
    trip_id: Mapped[str] = mapped_column(String(60))
    train_id: Mapped[str | None] = mapped_column(String(40))
    route_id: Mapped[str] = mapped_column(String(10))  # as in the feed, e.g. "6X"
    line: Mapped[str] = mapped_column(String(10), index=True)  # our line, e.g. "6"
    direction: Mapped[str | None] = mapped_column(String(1))  # "N" or "S"
    headsign: Mapped[str | None] = mapped_column(Text)  # where it's going
    final_station_id: Mapped[str | None] = mapped_column(String(10))
    start_date: Mapped[str] = mapped_column(String(8))  # YYYYMMDD, New York service day
    underway: Mapped[bool] = mapped_column(Boolean)  # has left its first station
    assigned: Mapped[bool] = mapped_column(Boolean)  # a real train is assigned
    first_seen_at: Mapped[datetime] = mapped_column(UTCDateTime)
    last_seen_at: Mapped[datetime] = mapped_column(UTCDateTime, index=True)
    last_seen_run_id: Mapped[int] = mapped_column(ForeignKey("fetch_runs.id"), index=True)


class StopArrival(Base):
    """The latest predicted arrival of one trip at one stop."""

    __tablename__ = "stop_arrivals"
    __table_args__ = (UniqueConstraint("trip_uid", "stop_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    trip_uid: Mapped[str] = mapped_column(ForeignKey("trips.uid"))
    stop_id: Mapped[str] = mapped_column(String(10))  # platform, e.g. "127S"
    station_id: Mapped[str] = mapped_column(String(10), index=True)  # station, e.g. "127"
    line: Mapped[str] = mapped_column(String(10))
    direction: Mapped[str | None] = mapped_column(String(1))
    arrival_time: Mapped[datetime] = mapped_column(UTCDateTime, index=True)
    first_seen_at: Mapped[datetime] = mapped_column(UTCDateTime)
    last_seen_at: Mapped[datetime] = mapped_column(UTCDateTime, index=True)
    last_seen_run_id: Mapped[int] = mapped_column(ForeignKey("fetch_runs.id"), index=True)


class Alert(Base):
    """A delay notice for one trip. The MTA feed only carries "Train delayed"."""

    __tablename__ = "alerts"
    __table_args__ = (UniqueConstraint("trip_uid", "text"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    trip_uid: Mapped[str] = mapped_column(String(80))
    line: Mapped[str] = mapped_column(String(10))
    text: Mapped[str] = mapped_column(String(200))
    first_seen_at: Mapped[datetime] = mapped_column(UTCDateTime)
    last_seen_at: Mapped[datetime] = mapped_column(UTCDateTime)
    last_seen_run_id: Mapped[int] = mapped_column(ForeignKey("fetch_runs.id"), index=True)


class Headway(Base):
    """One train's real arrival at one platform, and the gap since the train before.

    "Gap" (headway) is what riders feel: how long you wait between two trains
    of the same line, at the same platform, in the same direction.
    """

    __tablename__ = "headways"
    __table_args__ = (
        UniqueConstraint("trip_uid", "stop_id"),
        Index("ix_headways_line_arrived", "line", "arrived_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    trip_uid: Mapped[str] = mapped_column(String(80))
    stop_id: Mapped[str] = mapped_column(String(10))  # platform, e.g. "127S"
    station_id: Mapped[str] = mapped_column(String(10))
    line: Mapped[str] = mapped_column(String(10))
    direction: Mapped[str | None] = mapped_column(String(1))
    arrived_at: Mapped[datetime] = mapped_column(UTCDateTime, index=True)
    gap_seconds: Mapped[int] = mapped_column(Integer)


class LastTrain(Base):
    """When a train of a line last arrived at a platform: one row per line and
    platform, updated by the fetcher every minute. Small (about 1,000 rows),
    and the source of "no trains for 22 min"."""

    __tablename__ = "last_trains"

    line: Mapped[str] = mapped_column(String(10), primary_key=True)
    stop_id: Mapped[str] = mapped_column(String(10), primary_key=True)  # platform, e.g. "127S"
    direction: Mapped[str] = mapped_column(String(1))
    arrived_at: Mapped[datetime] = mapped_column(UTCDateTime, index=True)


class HourlyGap(Base):
    """Summary of one hour of gaps for one line and direction. Kept forever."""

    __tablename__ = "hourly_gaps"
    __table_args__ = (
        UniqueConstraint("line", "direction", "hour_start"),
        Index("ix_hourly_gaps_line_how", "line", "hour_of_week"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    line: Mapped[str] = mapped_column(String(10))
    direction: Mapped[str] = mapped_column(String(1))
    hour_start: Mapped[datetime] = mapped_column(UTCDateTime)
    hour_of_week: Mapped[int] = mapped_column(Integer)  # New York time, Monday 0:00 = 0
    train_count: Mapped[int] = mapped_column(Integer)
    median_gap_seconds: Mapped[float] = mapped_column(Float)
    p90_gap_seconds: Mapped[float] = mapped_column(Float)


class ScheduledGap(Base):
    """The timetable's typical gap for a line, direction and hour of the week."""

    __tablename__ = "scheduled_gaps"
    __table_args__ = (UniqueConstraint("line", "direction", "hour_of_week"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    line: Mapped[str] = mapped_column(String(10))
    direction: Mapped[str] = mapped_column(String(1))
    hour_of_week: Mapped[int] = mapped_column(Integer)  # New York time, Monday 0:00 = 0
    gap_seconds: Mapped[float] = mapped_column(Float)  # median over all platforms
    trains: Mapped[int] = mapped_column(Integer)  # scheduled arrivals behind it
    feed_version: Mapped[str] = mapped_column(String(100))
    computed_at: Mapped[datetime] = mapped_column(UTCDateTime)


class MapLayer(Base):
    """One piece of map data built from the MTA timetable, stored as JSON text:
    "stations", "segments" (track between stations) or "routing" (see
    fetcher/map_data.py). Replaced together once a week; about 300 KB in all."""

    __tablename__ = "map_layers"

    name: Mapped[str] = mapped_column(String(20), primary_key=True)
    body: Mapped[str] = mapped_column(Text)
    feed_version: Mapped[str] = mapped_column(String(100))
    computed_at: Mapped[datetime] = mapped_column(UTCDateTime)


class ServiceAlert(Base):
    """An MTA service alert: planned work, suspensions, delays and so on."""

    __tablename__ = "service_alerts"

    id: Mapped[str] = mapped_column(String(100), primary_key=True)  # the MTA's id
    alert_type: Mapped[str] = mapped_column(String(80))  # e.g. "Delays"
    title: Mapped[str] = mapped_column(Text)
    description: Mapped[str | None] = mapped_column(Text)
    period_text: Mapped[str | None] = mapped_column(Text)  # e.g. "Sat 2 AM to Mon 5 AM"
    updated_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    first_seen_at: Mapped[datetime] = mapped_column(UTCDateTime)
    last_seen_at: Mapped[datetime] = mapped_column(UTCDateTime, index=True)
    last_seen_run_id: Mapped[int] = mapped_column(ForeignKey("fetch_runs.id"), index=True)


class ServiceAlertLine(Base):
    """Which lines an alert affects (one row per line)."""

    __tablename__ = "service_alert_lines"

    alert_id: Mapped[str] = mapped_column(ForeignKey("service_alerts.id", ondelete="CASCADE"), primary_key=True)
    line: Mapped[str] = mapped_column(String(10), primary_key=True)


class ServiceAlertPeriod(Base):
    """When an alert is active. Planned work often has several periods."""

    __tablename__ = "service_alert_periods"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    alert_id: Mapped[str] = mapped_column(ForeignKey("service_alerts.id", ondelete="CASCADE"), index=True)
    starts_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    ends_at: Mapped[datetime | None] = mapped_column(UTCDateTime)  # None = until further notice


# --- Citi Bike (week 4) --------------------------------------------------------
# These tables are our map's backend only. Citi Bike's data policy forbids
# re-hosting the data as a stand-alone dataset, so the history tables are
# never exposed by the website: only "now" and a derived "usual" number.


class BikeStation(Base):
    """A Citi Bike station: where it is and how many docks it has. From the
    station_information feed; changes rarely."""

    __tablename__ = "bike_stations"

    station_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    lat: Mapped[float] = mapped_column(Float)
    lon: Mapped[float] = mapped_column(Float)
    capacity: Mapped[int] = mapped_column(Integer)
    region: Mapped[str] = mapped_column(String(40))  # "New York", "Jersey City" or "Hoboken"
    area: Mapped[str] = mapped_column(String(20), index=True)  # our hexagon, e.g. "3,-7"
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime)


class BikeStatus(Base):
    """What a station has right now: one row per station, overwritten every minute."""

    __tablename__ = "bike_status"

    station_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    bikes: Mapped[int] = mapped_column(Integer)  # all bikes, e-bikes included
    ebikes: Mapped[int] = mapped_column(Integer)
    docks: Mapped[int] = mapped_column(Integer)  # free docks
    in_service: Mapped[bool] = mapped_column(Boolean)  # installed, renting and returning
    reported_at: Mapped[datetime] = mapped_column(UTCDateTime)  # when the station last reported
    fetched_at: Mapped[datetime] = mapped_column(UTCDateTime)


class BikeSnapshot(Base):
    """A station's numbers each time they changed. Kept 7 days (BIKE_SNAPSHOT_KEEP_DAYS)."""

    __tablename__ = "bike_snapshots"
    __table_args__ = (Index("ix_bike_snapshots_station_at", "station_id", "at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    station_id: Mapped[str] = mapped_column(String(64))
    at: Mapped[datetime] = mapped_column(UTCDateTime, index=True)
    bikes: Mapped[int] = mapped_column(Integer)
    ebikes: Mapped[int] = mapped_column(Integer)
    docks: Mapped[int] = mapped_column(Integer)
    in_service: Mapped[bool] = mapped_column(Boolean)


class BikeHourly(Base):
    """One hour of one station, added up from every fetch in that hour (one
    "sample" a minute). The base for "emptier than usual". Kept 6 weeks."""

    __tablename__ = "bike_hourly"
    __table_args__ = (
        UniqueConstraint("station_id", "hour_start"),
        Index("ix_bike_hourly_station_how", "station_id", "hour_of_week"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    station_id: Mapped[str] = mapped_column(String(64))
    hour_start: Mapped[datetime] = mapped_column(UTCDateTime, index=True)
    hour_of_week: Mapped[int] = mapped_column(Integer)  # New York time, Monday 0:00 = 0
    samples: Mapped[int] = mapped_column(Integer)  # fetches while in service
    bikes_sum: Mapped[int] = mapped_column(Integer)
    min_bikes: Mapped[int] = mapped_column(Integer)
    empty_samples: Mapped[int] = mapped_column(Integer)
    full_samples: Mapped[int] = mapped_column(Integer)


class SourceData(Base):
    """The latest state of one outside source (bike feeds, radar, forecast):
    when we last got it, what time the data itself is from, the validators
    for "only send it if it changed", and for weather the data as JSON."""

    __tablename__ = "source_data"

    name: Mapped[str] = mapped_column(String(40), primary_key=True)
    data_time: Mapped[datetime | None] = mapped_column(UTCDateTime)  # the moment the data describes
    fetched_at: Mapped[datetime | None] = mapped_column(UTCDateTime)  # last successful download
    etag: Mapped[str | None] = mapped_column(String(200))
    last_modified: Mapped[str | None] = mapped_column(String(100))
    body: Mapped[str | None] = mapped_column(Text)


# --- events (week 5) -------------------------------------------------------------


class Event(Base):
    """One thing to do on one day, already merged across sources. The whole table is
    rebuilt a few times a day, so cancelled events vanish and moved ones move."""

    __tablename__ = "events"

    id: Mapped[str] = mapped_column(String(16), primary_key=True)
    series: Mapped[str] = mapped_column(String(16))  # the same for every day of a repeating event
    sources: Mapped[str] = mapped_column(String(80))  # "parks" or "parks,permits"
    title: Mapped[str] = mapped_column(String(200))
    category: Mapped[str] = mapped_column(String(20))  # see events/model.py
    day: Mapped[str] = mapped_column(String(10), index=True)  # New York day, "2026-12-22"
    starts_at: Mapped[datetime | None] = mapped_column(UTCDateTime)  # None: the source gives no time
    ends_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    over_at: Mapped[datetime] = mapped_column(UTCDateTime, index=True)  # when we may delete it
    place: Mapped[str] = mapped_column(String(200))
    borough: Mapped[str] = mapped_column(String(20))
    lat: Mapped[float | None] = mapped_column(Float)  # None: listed without a pin
    lon: Mapped[float | None] = mapped_column(Float)
    free: Mapped[bool] = mapped_column(Boolean)  # only when the source says so
    url: Mapped[str | None] = mapped_column(String(400))  # already checked against the allowlist
    quiet: Mapped[bool] = mapped_column(Boolean)
    permit_hours: Mapped[bool] = mapped_column(Boolean)


class EventPlace(Base):
    """The memory of events/places.py: every location we looked up once, found or not."""

    __tablename__ = "event_places"

    key: Mapped[str] = mapped_column(String(40), primary_key=True)
    lat: Mapped[float | None] = mapped_column(Float)
    lon: Mapped[float | None] = mapped_column(Float)
    borough: Mapped[str] = mapped_column(String(20))
    checked_at: Mapped[datetime] = mapped_column(UTCDateTime)


# --- buses (week 6) ----------------------------------------------------------------


class BusPattern(Base):
    """One path a bus route drives, from MTA's timetable (see buses/timetable.py)."""

    __tablename__ = "bus_patterns"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    feed: Mapped[str] = mapped_column(String(10), index=True)  # which of the six files
    shape: Mapped[str] = mapped_column(String(40))
    route: Mapped[str] = mapped_column(String(10), index=True)  # "B44+" is the B44 SBS
    direction: Mapped[int] = mapped_column(Integer)  # 0 or 1
    headsign: Mapped[str] = mapped_column(String(120))
    meters: Mapped[float] = mapped_column(Float)
    coords: Mapped[str] = mapped_column(Text)  # packed, see buses/paths.py
    stops: Mapped[str] = mapped_column(Text)  # JSON: [[stop id, meters from the start], ...]


class BusTrip(Base):
    """Which path a trip number drives. The live feed only knows the trip number."""

    __tablename__ = "bus_trips"

    trip_id: Mapped[str] = mapped_column(String(80), primary_key=True)
    pattern_id: Mapped[int] = mapped_column(Integer, index=True)


class BusStop(Base):
    __tablename__ = "bus_stops"

    stop_id: Mapped[str] = mapped_column(String(12), primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    lat: Mapped[float] = mapped_column(Float)
    lon: Mapped[float] = mapped_column(Float)
    cell: Mapped[str] = mapped_column(String(16), index=True)  # the map square it's in, "4826/6157"
    routes: Mapped[str] = mapped_column(Text)  # JSON list


class CorridorSpeed(Base):
    """Our own measurement: one hour of all buses on one priority corridor, added up.
    Speed = meters / seconds. Single positions are never stored."""

    __tablename__ = "corridor_speeds"

    corridor: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    hour_start: Mapped[datetime] = mapped_column(UTCDateTime, primary_key=True, index=True)
    meters: Mapped[float] = mapped_column(Float)
    seconds: Mapped[float] = mapped_column(Float)
    steps: Mapped[int] = mapped_column(Integer)  # how many times we saw a bus move (or stand still)


class CorridorMonth(Base):
    """Official speeds of one corridor in one month, next to the same month a year earlier.
    Only months newer than buses/data/corridor-speeds.json (see fetcher/corridors.py)."""

    __tablename__ = "corridor_months"

    corridor: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    month: Mapped[str] = mapped_column(String(7), primary_key=True)  # "2026-12"
    before: Mapped[float] = mapped_column(Float)  # mph, a year earlier
    now: Mapped[float] = mapped_column(Float)
    trips_before: Mapped[int] = mapped_column(Integer)
    trips_now: Mapped[int] = mapped_column(Integer)


def latest_ok_runs(session) -> dict[str, FetchRun]:
    """The newest successful fetch run of every feed, keyed by feed id."""
    newest = (
        select(FetchRun.feed_id, func.max(FetchRun.id).label("id"))
        .where(FetchRun.ok)
        .group_by(FetchRun.feed_id)
        .subquery()
    )
    runs = session.scalars(select(FetchRun).join(newest, FetchRun.id == newest.c.id))
    return {run.feed_id: run for run in runs}


def make_engine(url: str | None = None):
    """Connect to the database. The tables themselves come from migrations:
    run python -m nyc_pulse.migrate (the fetcher and Docker do it for you)."""
    engine = create_engine(normalize_database_url(url or database_url()))
    if engine.dialect.name == "sqlite":
        event.listen(engine, "connect", _tune_sqlite)
    return engine


def _tune_sqlite(dbapi_connection, _record):
    # WAL mode lets the website read while the fetcher writes, and the busy
    # timeout makes a reader wait a moment instead of failing on a lock.
    # synchronous=NORMAL is the recommended, much faster setting for WAL.
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA journal_mode=WAL")
    cursor.execute("PRAGMA synchronous=NORMAL")
    cursor.execute("PRAGMA busy_timeout=5000")
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.close()


def make_session_factory(engine):
    return sessionmaker(bind=engine, expire_on_commit=False)
