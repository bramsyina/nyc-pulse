"""NYC Parks public events, upcoming 14 days (NYC Open Data w3wp-dpdi, updated daily).

Every row has coordinates and an official page. We keep the facts (what, where,
when) and link to the page for the rest: no copied descriptions or photos.
"""

import re

from nyc_pulse.events.links import safe_link
from nyc_pulse.events.model import EventItem, clean_text, new_york_time, window

NAME = "parks"
CREDIT = "NYC Parks"
URL = "https://data.cityofnewyork.us/resource/w3wp-dpdi.json"
FIELDS = "guid,title,starttime,endtime,location,parknames,parkids,coordinates,categories,link,description"
MAX_ROWS = 5000

CANCELLED = re.compile(r"\b(cancel+ed|cancel+ation|postponed)\b", re.I)
HOLIDAY = re.compile(r"\b(holiday|christmas|santa|carol(s|ing)?|kwanzaa|menorah|hanukkah|chanukah|new year|nye|winter lantern|wreath|"
                     r"tree ?light|tree unveiling|creche|nativity|jingle|halloween|easter|thanksgiving|juneteenth|lunar new year|diwali)", re.I)
RACE = re.compile(r"\b(5k|10k|marathon|race|open run|championship|tournament)\b", re.I)

# Their categories -> ours; the first match wins.
CATEGORY_WORDS = [
    ("active", {"Fitness", "Exercise Classes", "Outdoor Fitness", "Dance Classes", "Yoga & Pilates Classes", "Sports",
                "Basketball/Netball", "Running/Jogging", "Swimming/Aquatics"}),
    ("culture", {"Art", "Arts & Crafts", "History", "Music", "Concerts", "Theater", "Film", "Dance", "Tours", "Talks", "Exhibitions"}),
    ("nature", {"Nature", "Urban Park Rangers", "Wildlife", "Hiking", "Birding", "Astronomy", "Gardening", "Fishing", "Walking", "Waterfront"}),
    ("market", {"Markets", "Farmers Markets"}),
]
BOROUGH_LETTERS = {"M": "Manhattan", "B": "Brooklyn", "Q": "Queens", "X": "Bronx", "R": "Staten Island"}

# "Free" only when the text plainly says so: never for "free parking", "feel free" or
# "free with museum admission".
SAYS_FREE = re.compile(
    r"\b(admission is free|free admission|free of charge|free and open to|(event|program|class|tour|workshop|concert|performance)s? (is|are) free"
    r"|(is|are) free(?= ?[.,!;]| and\b| to (the public|all)|$)"
    r"|(a|our|this|these|join us for( a)?) free,? [\w\- ,]{0,40}?(event|program|class|tour|workshop|concert|performance|fitness|yoga|clinic|walk|hike)"
    r"|free (event|program|class|tour|workshop|concert|performance|yoga|fitness|clinic|walk|hike))", re.I)
NOT_FREE = re.compile(r"free (with|for members|after)|members? free|(?<!\w)\$ ?\d|tickets? (are|cost|from)", re.I)


def says_free(text: str) -> bool:
    return bool(SAYS_FREE.search(text)) and not NOT_FREE.search(text)


def category_of(title: str, categories: list[str]) -> str:
    if HOLIDAY.search(title):
        return "holiday"
    for ours, theirs in CATEGORY_WORDS:
        if theirs.intersection(categories):
            return ours
    return "active" if RACE.search(title) else "community"


def point_of(text) -> tuple[float | None, float | None]:
    """"40.77, -73.95; 40.78, -73.96" -> the first point, if it's really in New York."""
    try:
        lat, lon = (float(number) for number in str(text).split(";")[0].split(","))
    except ValueError:
        return None, None
    return (lat, lon) if 40.45 < lat < 40.95 and -74.3 < lon < -73.65 else (None, None)


def parse(rows: list[dict], now) -> list[EventItem]:
    first_day, last_day = window(now)
    items = []
    for row in rows:
        title = clean_text(row.get("title"))
        categories = [part.strip() for part in str(row.get("categories") or "").split("|")]
        day = str(row.get("starttime") or "")[:10]
        starts_at = new_york_time(row.get("starttime"))
        if not title or not row.get("guid") or starts_at is None or CANCELLED.search(title):
            continue
        if not first_day.isoformat() <= day <= last_day.isoformat() or "Virtual/Online Events" in categories:
            continue  # an online event has no place on a map
        ends_at = new_york_time(row.get("endtime"))
        lat, lon = point_of(row.get("coordinates"))
        letter = str(row.get("parkids") or "")[:1].upper()
        category = category_of(title, categories)
        link = row.get("link")
        items.append(EventItem(
            source=NAME, source_id=str(row["guid"]), title=title, category=category,
            day=type(first_day).fromisoformat(day),
            starts_at=None if str(row["starttime"])[11:16] in ("00:00", "00:01") else starts_at,
            ends_at=ends_at if ends_at and ends_at > starts_at else None,
            place=clean_text(row.get("location") or row.get("parknames")), borough=BOROUGH_LETTERS.get(letter, ""),
            lat=lat, lon=lon,
            free=says_free(clean_text(f"{title}. {row.get('description') or ''}", 5000)),
            url=safe_link(link.get("url") if isinstance(link, dict) else link),
            quiet=category == "active" and not RACE.search(title),
        ))
    return items


def fetch(get_json, now) -> list[EventItem]:
    return parse(get_json(URL, {"$select": FIELDS, "$order": "guid", "$limit": MAX_ROWS}), now)
