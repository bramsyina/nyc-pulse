"""Helpers the pages and the API share: a database session and the current time.

create_app() puts the session factory and the clock in app.config, so tests
can swap in their own database and a fixed "now".
"""

from datetime import datetime

from flask import current_app
from sqlalchemy.orm import Session

from nyc_pulse.thresholds import STALE_AFTER


def db_session() -> Session:
    return current_app.config["SESSION_FACTORY"]()


def now() -> datetime:
    return current_app.config["CLOCK"]()


def iso(moment: datetime | None) -> str | None:
    """UTC time as ISO 8601 text for the API, e.g. "2026-12-19T15:10:00Z"."""
    if moment is None:
        return None
    return moment.isoformat().replace("+00:00", "Z")


def data_age(moment: datetime, data_time: datetime | None) -> dict:
    """How old a source's data is, and whether that's too old to show as live."""
    age = max(0, round((moment - data_time).total_seconds())) if data_time else None
    return {
        "data_time": round(data_time.timestamp()) if data_time else None,
        "age_seconds": age,
        "stale": age is None or age > STALE_AFTER.total_seconds(),
    }
