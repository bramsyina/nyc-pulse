"""Settings shared by the fetcher and the website.

Settings come from environment variables, which python-dotenv fills from the
.env file in the project folder. Nothing secret is hard-coded here.
"""

import os
from pathlib import Path
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(PROJECT_ROOT / ".env")

# All times are stored in UTC and only turned into New York time for display.
# We never use the computer's own clock zone: Bram's PC is in Amsterdam.
NEW_YORK = ZoneInfo("America/New_York")

DEFAULT_DATABASE_PATH = PROJECT_ROOT / "data" / "nyc_pulse.db"


def database_url() -> str:
    """The SQLAlchemy URL from .env, or a local SQLite file when it's empty."""
    url = os.environ.get("DATABASE_URL", "").strip()
    if url:
        return url
    DEFAULT_DATABASE_PATH.parent.mkdir(exist_ok=True)
    return f"sqlite:///{DEFAULT_DATABASE_PATH.as_posix()}"
