"""The events job: every half hour, see if a source is due, and rebuild the list.

    1. a source is read once every 6 hours (so 4 times a day; the city updates them daily)
    2. its events are cleaned, filtered and placed on the map (nyc_pulse/events/)
    3. its latest list is kept as JSON in source_data, so when a source is down we go on
       with what it said last
    4. all lists are merged and replace the events table in one go: a cancelled event is
       simply not there anymore, a moved one has its new time
    5. events that are over are left out, within the hour

Never log an error's own text here: for a source with a key in its address, that text
could hold the key. short_error() says what went wrong without it.
"""

import json
import logging
from dataclasses import asdict
from datetime import date, datetime, time, timedelta, timezone

import requests
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from nyc_pulse.config import NEW_YORK, USER_AGENT
from nyc_pulse.db import Event, EventPlace
from nyc_pulse.events import parks, permits
from nyc_pulse.events.merge import merge
from nyc_pulse.events.model import EventItem
from nyc_pulse.events.places import borough_at, find_places, lookup_key
from nyc_pulse.fetcher.polite import source

log = logging.getLogger(__name__)

# In order of trust: the first source's facts win when an event is in more than one.
SOURCES = [parks, permits]

FETCH_EVERY = timedelta(hours=6)
TIMEOUT_SECONDS = 40
KEEP_AFTER_END = timedelta(minutes=30)
UNKNOWN_LENGTH = timedelta(hours=3)  # how long we show an event whose end isn't given
LOOK_AGAIN_AFTER = timedelta(days=7)  # for places we couldn't find
FORGET_PLACE_AFTER = timedelta(days=120)
MAX_BOROUGH_LOOKUPS = 40  # per run; the rest follow in the next one


def get_json(url: str, params: dict) -> list[dict]:
    response = requests.get(url, params=params, headers={"User-Agent": USER_AGENT, "Accept": "application/json"}, timeout=TIMEOUT_SECONDS)
    response.raise_for_status()
    rows = response.json()
    if not isinstance(rows, list):
        raise ValueError("expected a list")
    return rows


def short_error(error: Exception) -> str:
    """What went wrong, without the address or any text from outside."""
    status = getattr(getattr(error, "response", None), "status_code", None)
    return f"{type(error).__name__}{f' (HTTP {status})' if status else ''}"


# --- keeping each source's latest list ----------------------------------------------------------


def to_json(items: list[EventItem]) -> str:
    return json.dumps([asdict(item) for item in items], default=lambda value: value.isoformat(), separators=(",", ":"))


def from_json(text: str | None) -> list[EventItem]:
    items = []
    for row in json.loads(text or "[]"):
        row["day"] = date.fromisoformat(row["day"])
        row["area_ids"] = tuple(row["area_ids"])
        for name in ("starts_at", "ends_at"):
            row[name] = datetime.fromisoformat(row[name]) if row[name] else None
        items.append(EventItem(**row))
    return items


# --- places ------------------------------------------------------------------------------------


def place_items(session: Session, items: list[EventItem], download, now: datetime) -> None:
    """Fill in lat/lon for events that only have a text, and the borough for those without."""
    places = {place.key: place for place in session.scalars(select(EventPlace))}

    def known(key: str) -> bool:
        place = places.get(key)
        found = place is not None and (place.lat is not None or place.borough)
        return place is not None and (found or now - place.checked_at < LOOK_AGAIN_AFTER)

    def remember(key: str, lat, lon, borough: str) -> None:
        places[key] = session.merge(EventPlace(key=key, lat=lat, lon=lon, borough=borough, checked_at=now))

    texts = {lookup_key(i.borough, i.area_ids, i.location_text): i for i in items if i.lat is None and i.location_text}
    missing = {key: (i.borough, i.area_ids, i.location_text) for key, i in texts.items() if not known(key)}
    if missing:
        try:
            for key, point in find_places(missing, download).items():
                remember(key, *(point or (None, None)), missing[key][0])
        except Exception as error:  # these events are listed without a pin until the next try
            log.warning("event places failed: %s", short_error(error))
    for item in items:
        if item.lat is None and item.location_text:
            place = places.get(lookup_key(item.borough, item.area_ids, item.location_text))
            if place is not None:
                item.lat, item.lon = place.lat, place.lon

    lookups = 0
    for item in items:
        if item.borough or item.lat is None:
            continue
        key = lookup_key("", (), f"{item.lat:.4f},{item.lon:.4f}")
        if not known(key) and lookups < MAX_BOROUGH_LOOKUPS:
            lookups += 1
            try:
                remember(key, item.lat, item.lon, borough_at((item.lat, item.lon), download))
            except Exception as error:
                log.warning("event borough failed: %s", short_error(error))
                lookups = MAX_BOROUGH_LOOKUPS  # their server has trouble: stop asking
        item.borough = places[key].borough if key in places else ""


# --- the job ----------------------------------------------------------------------------------


def over_at(item: EventItem) -> datetime:
    """When an event is really over. Without a start time: at the end of its New York day."""
    midnight = datetime.combine(item.day + timedelta(days=1), time(), tzinfo=NEW_YORK).astimezone(timezone.utc)
    if item.ends_at:
        return item.ends_at + KEEP_AFTER_END
    return item.starts_at + UNKNOWN_LENGTH if item.starts_at else midnight


def rebuild_events(session: Session, now: datetime) -> int:
    lists = [from_json(source(session, f"events:{module.NAME}").body) for module in SOURCES]
    session.execute(delete(Event))
    seen = set()
    for item, names in merge(lists):
        if over_at(item) <= now or item.id in seen:
            continue
        seen.add(item.id)
        session.add(Event(
            id=item.id, series=item.series, sources=",".join(names), title=item.title, category=item.category,
            day=item.day.isoformat(), starts_at=item.starts_at, ends_at=item.ends_at, over_at=over_at(item),
            place=item.place, borough=item.borough, lat=item.lat, lon=item.lon, free=item.free, url=item.url,
            quiet=item.quiet, permit_hours=item.permit_hours,
        ))
    return len(seen)


def refresh_events(session: Session, now: datetime, download=get_json) -> str | None:
    """Read the sources that are due, then rebuild the events table."""
    notes = []
    for module in SOURCES:
        state = source(session, f"events:{module.NAME}")
        if state.fetched_at is not None and now - state.fetched_at < FETCH_EVERY:
            continue
        try:
            items = module.fetch(download, now)
            if not items:
                raise ValueError("no events at all")  # more likely their problem than an empty city
        except Exception as error:
            log.warning("events from %s failed: %s", module.NAME, short_error(error))
            notes.append(f"{module.NAME} failed")
            continue
        place_items(session, items, download, now)
        state.body, state.fetched_at, state.data_time = to_json(items), now, now
        notes.append(f"{module.NAME} {len(items)}")
    session.execute(delete(EventPlace).where(EventPlace.checked_at < now - FORGET_PLACE_AFTER))
    total = rebuild_events(session, now)
    session.commit()
    return f"events {total} ({', '.join(notes)})" if notes else None
