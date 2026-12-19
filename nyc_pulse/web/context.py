"""Helpers the pages and the API share: a database session and the current time.

create_app() puts the session factory and the clock in app.config, so tests
can swap in their own database and a fixed "now".
"""

from datetime import datetime

from flask import current_app
from sqlalchemy.orm import Session


def db_session() -> Session:
    return current_app.config["SESSION_FACTORY"]()


def now() -> datetime:
    return current_app.config["CLOCK"]()


def iso(moment: datetime | None) -> str | None:
    """UTC time as ISO 8601 text for the API, e.g. "2026-12-19T15:10:00Z"."""
    if moment is None:
        return None
    return moment.isoformat().replace("+00:00", "Z")
