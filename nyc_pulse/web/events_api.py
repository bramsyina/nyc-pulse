"""What's on, for our map and the Tonight list: GET /api/events

All events from today to 14 days ahead, already merged, filtered and placed by the
fetcher (nyc_pulse/fetcher/events.py). It's one small list for everyone, so the
browser can switch days, filter and sort by itself, and a visitor's location never
has to be sent to us.

Titles and places are outside text: the page inserts them as text only. Links were
checked when stored and are checked again here.
"""

import re
import threading
from datetime import datetime, timedelta

from flask import Blueprint, current_app, jsonify
from sqlalchemy import select

from nyc_pulse.config import NEW_YORK
from nyc_pulse.db import Event, SourceData
from nyc_pulse.events.links import safe_link
from nyc_pulse.events.model import CATEGORIES, window
from nyc_pulse.fetcher.events import SOURCES
from nyc_pulse.web.context import db_session, now
from nyc_pulse.web.security import error_response

events_api = Blueprint("events_api", __name__, url_prefix="/api/events")

MAX_AGE = 300  # the sources change once a day; five minutes keeps "tonight" and "over" right
CACHE_SECONDS = 60
OLD_AFTER = timedelta(hours=36)  # the page then says the list may be out of date
EVENING_FROM = 17  # "tonight" starts at 5 PM in New York

_lock = threading.Lock()


def is_tonight(event: Event, today: str) -> bool:
    """Today, with a real start time, and on in the evening: it starts from 5 PM, or it
    started this afternoon and goes on until at least 7 PM."""
    if event.day != today or event.starts_at is None:
        return False
    start = event.starts_at.astimezone(NEW_YORK)
    if start.hour >= EVENING_FROM:
        return True
    end = event.ends_at.astimezone(NEW_YORK) if event.ends_at else start
    return start.hour >= 12 and (end.hour >= EVENING_FROM + 2 or end.date() > start.date())


# "Big" only means: the kind of event that is made for a crowd, going by its name. The sources
# give no visitor numbers, so neither do we. Indoor rooms and children's versions are left out.
BIG_NAMES = re.compile(r"\b(festival|parade|procession|concert|carnival|fireworks|marathon|\d+k|street fair|caroling|"
                       r"(tree|menorah) lighting|new year'?s eve|nye)\b", re.I)
SMALL_NAMES = re.compile(r"\b(kids?|children|toddlers?|workshop|class|rehearsal)\b", re.I)
SMALL_PLACES = re.compile(r"\b((recreation|nature|community|visitor) center|library|school|museum|house)\b", re.I)


def is_big(event: Event) -> bool:
    title = event.title.replace("’", "'")
    return bool(BIG_NAMES.search(title)) and not event.quiet and not SMALL_NAMES.search(title) and not SMALL_PLACES.search(event.place)


def _seconds(moment: datetime | None) -> int | None:
    return round(moment.timestamp()) if moment else None


def _event(event: Event, today: str) -> dict:
    row = {
        "id": event.id, "series": event.series, "title": event.title, "category": event.category,
        "day": event.day, "start": _seconds(event.starts_at), "end": _seconds(event.ends_at),
        "place": event.place, "borough": event.borough, "tonight": is_tonight(event, today),
        "free": event.free, "quiet": event.quiet, "permit_hours": event.permit_hours, "big": is_big(event),
        "url": safe_link(event.url), "sources": event.sources.split(","),
    }
    if event.lat is not None:
        row["lat"], row["lon"] = round(event.lat, 5), round(event.lon, 5)
    return {key: value for key, value in row.items() if value not in (None, False, "")}  # absent = no / unknown


@events_api.get("")
def events_list():
    moment = now()
    cache = current_app.extensions.setdefault("nyc_pulse_events", {})
    bucket = int(moment.timestamp() // CACHE_SECONDS)
    with _lock:
        if cache.get("bucket") != bucket:
            first, last = (day.isoformat() for day in window(moment))
            with db_session() as session:
                states = {name: session.get(SourceData, f"events:{name}") for name in (module.NAME for module in SOURCES)}
                rows = session.scalars(
                    select(Event).where(Event.over_at > moment, Event.day <= last).order_by(Event.day, Event.starts_at, Event.title)
                ).all()
            fetched = [state.fetched_at for state in states.values() if state and state.fetched_at]
            if not fetched:
                return error_response(503, "The events aren't ready yet. Try again in a few minutes.")
            cache["body"] = {
                "today": first, "last_day": last,
                "updated": _seconds(min(fetched)), "stale": moment - min(fetched) > OLD_AFTER,
                "categories": CATEGORIES,
                "sources": {module.NAME: module.CREDIT for module in SOURCES},
                "events": [_event(row, first) for row in rows],
            }
            cache["bucket"] = bucket
        body = cache["body"]
    response = jsonify(body)
    response.cache_control.public = True
    response.cache_control.max_age = MAX_AGE
    return response
