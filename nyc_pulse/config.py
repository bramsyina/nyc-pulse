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

SITE_URL = "https://nycpulse.dev"  # for the few places that need a full address, like link previews

# Sent with every request, so the MTA, Citi Bike and NOAA/NWS can see who is
# calling and find us. NWS asks for contact details here: the site and its
# public code, no personal email.
USER_AGENT = "nyc-pulse/0.5 (+https://nycpulse.dev; https://github.com/bramsyina/nyc-pulse)"

# Where the city tiles (buildings and trees, see nyc_pulse/city/build.py) live.
CITY_TILES_DIR = Path(os.environ.get("CITY_TILES_DIR", PROJECT_ROOT / "data" / "tiles"))


def database_url() -> str:
    """The SQLAlchemy URL from .env, or a local SQLite file when it's empty."""
    url = os.environ.get("DATABASE_URL", "").strip()
    if url:
        return url
    DEFAULT_DATABASE_PATH.parent.mkdir(exist_ok=True)
    return f"sqlite:///{DEFAULT_DATABASE_PATH.as_posix()}"


def normalize_database_url(url: str) -> str:
    """Make PostgreSQL URLs use the psycopg (version 3) driver we install.

    Hosting companies hand out URLs like "postgres://..." or
    "postgresql://...", which SQLAlchemy would read as the older psycopg2.
    """
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix) :]
    return url
