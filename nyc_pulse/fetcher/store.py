"""Save a parsed feed into the database.

Trips, arrivals and alerts are "upserted": insert the row, or if it already
exists (same trip, same stop) update it with the newest prediction. That keeps
one row per trip and stop instead of a new copy every minute.
"""

from datetime import datetime

from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.orm import Session

from nyc_pulse.db import Alert, FetchRun, StopArrival, Trip
from nyc_pulse.fetcher.parse import ParsedFeed

# SQLite allows at most 32,766 values in one statement; stay well below it.
BATCH_SIZE = 500


def record_failed_run(session: Session, feed_id: str, fetched_at: datetime, error: str) -> FetchRun:
    run = FetchRun(feed_id=feed_id, fetched_at=fetched_at, ok=False, error=error[:1000])
    session.add(run)
    session.commit()
    return run


def save_feed(session: Session, parsed: ParsedFeed, fetched_at: datetime) -> FetchRun:
    """Store one successfully parsed feed and return its FetchRun row."""
    run = FetchRun(
        feed_id=parsed.feed_id,
        fetched_at=fetched_at,
        feed_timestamp=parsed.feed_timestamp,
        ok=True,
        trip_count=len(parsed.trips),
        arrival_count=len(parsed.arrivals),
    )
    session.add(run)
    session.flush()  # gives run.id, which the rows below point to

    seen = {"last_seen_at": fetched_at, "last_seen_run_id": run.id}
    first_seen = {"first_seen_at": fetched_at}

    trip_rows = {t.uid: {**vars(t), "feed_id": parsed.feed_id, **seen, **first_seen} for t in parsed.trips}
    _upsert(session, Trip, list(trip_rows.values()), key=["uid"])

    arrival_rows = {(a.trip_uid, a.stop_id): {**vars(a), **seen, **first_seen} for a in parsed.arrivals}
    _upsert(session, StopArrival, list(arrival_rows.values()), key=["trip_uid", "stop_id"])

    alert_rows = {(a.trip_uid, a.text): {**vars(a), **seen, **first_seen} for a in parsed.alerts}
    _upsert(session, Alert, list(alert_rows.values()), key=["trip_uid", "text"])

    session.commit()
    return run


def _upsert(session: Session, model, rows: list[dict], key: list[str]) -> None:
    """Insert rows; when a row with the same key exists, update it instead.

    The rows above are de-duplicated by key first, because one statement may
    not update the same row twice. first_seen_at is only set on insert.
    """
    if not rows:
        return
    dialect = session.get_bind().dialect.name
    insert = {"sqlite": sqlite.insert, "postgresql": postgresql.insert}[dialect]
    update_columns = [c for c in rows[0] if c not in key and c != "first_seen_at"]

    for start in range(0, len(rows), BATCH_SIZE):
        statement = insert(model).values(rows[start : start + BATCH_SIZE])
        statement = statement.on_conflict_do_update(
            index_elements=key,
            set_={column: statement.excluded[column] for column in update_columns},
        )
        session.execute(statement)
