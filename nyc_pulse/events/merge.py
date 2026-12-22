"""The same event from two sources (or twice from one) becomes one event.

Two rows are the same event when they're on the same New York day, their names
say the same, and they're at the same place. Sources come in order of trust: the
first one's facts win, and a later one only fills in what's missing.
"""

from collections import defaultdict
from datetime import timedelta

from nyc_pulse.events.model import EventItem, plain
from nyc_pulse.events.places import meters

SAME_PLACE_METERS = 800  # in a big park, the permit area and the meeting point can be this far apart
FILLER = {"the", "a", "an", "at", "in", "of", "and", "nyc", "park", "event", "2026", "2027", "2028", "annual"}


def key_words(text: str) -> set[str]:
    return set(plain(text).split()) - FILLER


def same_name(a: EventItem, b: EventItem) -> bool:
    one, other = key_words(a.title), key_words(b.title)
    if not one or not other:
        return plain(a.title) == plain(b.title)
    if one == other:
        return True
    # "First Day Hike" is also "First Day Hike: Van Cortlandt Park", but one shared
    # word ("Yoga") isn't enough.
    if len(one) > len(other):
        one, other, a, b = other, one, b, a
    return len(one & other) >= 2 and one <= other | key_words(b.place)


def same_place(a: EventItem, b: EventItem) -> bool:
    if a.lat is not None and b.lat is not None:
        return meters((a.lat, a.lon), (b.lat, b.lon)) <= SAME_PLACE_METERS
    one, other = key_words(a.place), key_words(b.place)
    return bool(one and other) and (one <= other or other <= one) and (a.borough == b.borough or not a.borough or not b.borough)


def same_time(a: EventItem, b: EventItem) -> bool:
    if a.starts_at is None or b.starts_at is None:
        return True
    if a.permit_hours != b.permit_hours:  # a permit often starts hours earlier, to set up
        return abs(a.starts_at - b.starts_at) <= timedelta(hours=5)
    # Two classes with the same name on one day are two events.
    return a.starts_at == b.starts_at or a.permit_hours


def merge(sources: list[list[EventItem]]) -> list[tuple[EventItem, list[str]]]:
    """[(event, names of the sources it's in)], by day and time."""
    by_day: dict = defaultdict(list)
    for items in sources:
        for item in items:
            for kept, names in by_day[item.day]:
                if same_name(kept, item) and same_place(kept, item) and same_time(kept, item):
                    if kept.lat is None:
                        kept.lat, kept.lon = item.lat, item.lon
                    kept.borough = kept.borough or item.borough
                    kept.url = kept.url or item.url
                    if item.source not in names:
                        names.append(item.source)
                    break
            else:
                by_day[item.day].append((item, [item.source]))
    merged = [entry for day in sorted(by_day) for entry in by_day[day]]
    return sorted(merged, key=lambda entry: (entry[0].day, entry[0].starts_at.timestamp() if entry[0].starts_at else 0, entry[0].title))
