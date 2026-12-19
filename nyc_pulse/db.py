"""Database tables and connection, using SQLAlchemy.

SQLite in development, PostgreSQL online: only DATABASE_URL changes.

How "what is running now" works: every time the fetcher reads a feed it adds a
row to fetch_runs. Trips, stop arrivals and alerts are updated in place and
remember the id of the last run that saw them (last_seen_run_id). Something is
"current" when it was seen by the newest successful run of its feed. Rows that
drop out of the feed stay in the table, which gives us history for week 2:
the last prediction for a stop is roughly when the train really arrived.
"""

from datetime import datetime, timezone

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    TypeDecorator,
    UniqueConstraint,
    create_engine,
    event,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker

from nyc_pulse.config import database_url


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
    fetched_at: Mapped[datetime] = mapped_column(UTCDateTime)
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
    headsign: Mapped[str | None] = mapped_column(String(80))  # where it's going
    final_station_id: Mapped[str | None] = mapped_column(String(10))
    start_date: Mapped[str] = mapped_column(String(8))  # YYYYMMDD, New York service day
    underway: Mapped[bool] = mapped_column(Boolean)  # has left its first station
    assigned: Mapped[bool] = mapped_column(Boolean)  # a real train is assigned
    first_seen_at: Mapped[datetime] = mapped_column(UTCDateTime)
    last_seen_at: Mapped[datetime] = mapped_column(UTCDateTime)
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
    arrival_time: Mapped[datetime] = mapped_column(UTCDateTime)
    first_seen_at: Mapped[datetime] = mapped_column(UTCDateTime)
    last_seen_at: Mapped[datetime] = mapped_column(UTCDateTime)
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


def make_engine(url: str | None = None):
    """Create the engine and the tables if they don't exist yet."""
    engine = create_engine(url or database_url())
    if engine.dialect.name == "sqlite":
        event.listen(engine, "connect", _tune_sqlite)
    Base.metadata.create_all(engine)
    return engine


def _tune_sqlite(dbapi_connection, _record):
    # WAL mode lets the website read while the fetcher writes, and the busy
    # timeout makes a reader wait a moment instead of failing on a lock.
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA journal_mode=WAL")
    cursor.execute("PRAGMA busy_timeout=5000")
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.close()


def make_session_factory(engine):
    return sessionmaker(bind=engine, expire_on_commit=False)
