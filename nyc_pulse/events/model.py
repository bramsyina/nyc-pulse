"""The shape every event source is turned into, and how we clean outside text."""

import hashlib
import html
import re
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

from nyc_pulse.config import NEW_YORK

DAYS_AHEAD = 14  # today plus the next 14 days

# What the city's data really contains (checked December 2026), not a wish list.
CATEGORIES = {
    "holiday": "Holiday & seasonal",
    "culture": "Arts & history",
    "nature": "Nature & parks",
    "market": "Markets",
    "active": "Fitness & runs",
    "community": "Community",
}
BOROUGHS = ("Manhattan", "Brooklyn", "Queens", "Bronx", "Staten Island")


@dataclass
class EventItem:
    source: str  # "parks"
    source_id: str  # the source's own id, plus the day when it repeats
    title: str
    category: str  # a key of CATEGORIES
    day: date  # the New York day it starts on
    starts_at: datetime | None  # UTC; None when the source gives no real time
    ends_at: datetime | None
    place: str
    borough: str = ""  # one of BOROUGHS, or "" when unknown
    lat: float | None = None  # None: listed without a pin, never a guess
    lon: float | None = None
    free: bool = False  # True only when the source says so
    url: str | None = None  # an official page that passed links.safe_link
    quiet: bool = False  # routine classes and long-running displays: a smaller marker
    permit_hours: bool = False  # the times are the permit's and may include setting up
    # Only for finding the place (see places.py); not stored with the event.
    area_ids: tuple[str, ...] = ()
    location_text: str = ""

    @property
    def id(self) -> str:
        return hashlib.sha1(f"{self.source}:{self.source_id}".encode()).hexdigest()[:12]

    @property
    def series(self) -> str:
        """The same for every day of a repeating event, so a list can show it once."""
        return hashlib.sha1(f"{plain(self.title)}|{plain(self.place)}".encode()).hexdigest()[:12]


def clean_text(value, limit: int = 160) -> str:
    """Outside text -> one plain line. Entities are decoded and tags dropped; what's left is
    still untrusted, so the page only ever inserts it as text, never as HTML."""
    text = html.unescape(html.unescape(str(value or "")))
    text = re.sub(r"<[^<>]*>", " ", text)
    # Control and "format" characters can hide or reverse text (e.g. U+202E).
    text = "".join(" " if unicodedata.category(c) in ("Cc", "Zl", "Zp") else c for c in text if unicodedata.category(c) != "Cf")
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def plain(text: str) -> str:
    """Lower case letters and digits only, for comparing names."""
    return " ".join(re.findall(r"[a-z0-9]+", text.lower().replace("'", "").replace("’", "")))


def new_york_time(value) -> datetime | None:
    """"2026-12-22T19:30:00.000" as New York wall-clock time -> UTC. None if it isn't a time.

    Daylight saving: an hour that happens twice (November) means the first one; an hour
    that doesn't exist (March, 2:30 AM) becomes the real moment an hour later.
    """
    try:
        local = datetime.fromisoformat(str(value).removesuffix("Z")).replace(tzinfo=NEW_YORK, fold=0)
    except ValueError:
        return None
    return local.astimezone(timezone.utc)


def window(now: datetime) -> tuple[date, date]:
    """The first and last New York day we show."""
    today = now.astimezone(NEW_YORK).date()
    return today, today + timedelta(days=DAYS_AHEAD)
