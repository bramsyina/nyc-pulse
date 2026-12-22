"""NYC Permitted Event Information (NYC Open Data tvpp-9vvx, updated daily).

This is the city's permit administration, not an events guide: more than half is
sports field bookings, and much of the rest is lawn closures, construction and
school activities. So we keep only what reads like something you could go to.
Private or sensitive gatherings (weddings, vigils, protests, health outreach) are
left out on purpose. Permits have no web page and no coordinates (see places.py).
"""

import re
from collections import Counter
from datetime import timedelta

from nyc_pulse.events.model import BOROUGHS, EventItem, clean_text, new_york_time, plain, window
from nyc_pulse.events.parks import CANCELLED, HOLIDAY, RACE

NAME = "permits"
CREDIT = "NYC Permitted Event Information"
URL = "https://data.cityofnewyork.us/resource/tvpp-9vvx.json"
FIELDS = "event_id,event_name,start_date_time,end_date_time,event_type,event_borough,event_location,cemsid"
MAX_ROWS = 5000

# Whole kinds of permits nobody wants on a map.
ROUTINE_TYPES = ("Sport - Youth", "Sport - Adult", "Production Event", "Theater Load in and Load Outs",
                 "Open Street Partner Event", "Block Party", "Construction")
ROUTINE_NAMES = re.compile(
    r"closure|\bclosed\b|construction|renovation|maintenance|amplified|installation|structure|stanchion|street displays|"
    r"miscellaneous|^celebration$|^party$|^special event$|permit|^test\b|confetti test|load.?in|set.?up|"
    r"after.?school|after ?care|(outdoor|open) learning|practice|field day|skate school|surf school|jazz band|"
    r"model (air|heli|plane)|radio control|hort helper|work day|preserve culture", re.I)
PRIVATE_NAMES = re.compile(
    r"wedding|birthday|baby shower|funeral|memorial service|vigil|holy hour|prayer|protest|rally|demonstration|witness for|"
    r"medical|health|outreach|tabling|street beat|giveaway|food distribution", re.I)
MARKET = re.compile(r"market|grownyc", re.I)
NATURE = re.compile(r"\b(bird|birding|hike|nature|wildlife|astronomy|campfire|mushroom|seal|ranger)", re.I)
CULTURE = re.compile(r"\b(concert|music|art|arts|film|theat(er|re)|dance|exhibit|performance|puppet)\b", re.I)
PUBLIC_WORDS = re.compile(r"\b(festival|fest|fair|parade|procession|celebration|ceremony|fireworks|carnival|block party|open house|"
                          r"tour|trivia|sing|lighting|cleanup|clean.up|show|day)\b", re.I)
NEW_YEARS_EVE = re.compile(r"\bnye\b|new year'?s eve", re.I)
ONGOING_DAYS = 5  # a permit for this many days is a display or a season, not one event
ACRONYMS = {"nyc", "nye", "nyrr", "5k", "10k"}


def is_routine(name: str, kind: str) -> bool:
    if kind in ROUTINE_TYPES or ROUTINE_NAMES.search(name) or PRIVATE_NAMES.search(name):
        return True
    # A park permit under a name that says nothing public ("Celebration", a person's name)
    # is most likely someone's own party: leave it alone.
    return kind == "Special Event" and category_of(name, kind) == "community" and not PUBLIC_WORDS.search(name)


def category_of(name: str, kind: str) -> str:
    if kind == "Farmers Market" or (MARKET.search(name) and "holiday" not in name.lower()):
        return "market"
    for category, words in (("holiday", HOLIDAY), ("active", RACE), ("nature", NATURE), ("culture", CULTURE)):
        if words.search(name):
            return category
    return "community"


def readable_name(name: str) -> str:
    """"VIRGEN DE LA NUBE PROCESSION" -> "Virgen De La Nube Procession"."""
    if not name.isupper() or len(name.split()) < 3:
        return name
    return " ".join(word if word.lower() in ACRONYMS else word.capitalize() for word in name.split())


def place_name(location: str) -> str:
    """The first place of a permit, readable: "Central Park: Bandshell" -> "Bandshell, Central Park"."""
    first = " ".join(re.split(r"\s*,\s*(?=[^,]*(?::| between ))", location)[0].split())
    if ":" in first:
        park, _, area = (part.strip() for part in first.partition(":"))
        area = re.split(r"\s+\S+ between ", area)[0] if " between " in area else area
        return park if plain(area).startswith(plain(park)) or plain(area).endswith("whole park") else f"{area}, {park}"
    return " ".join(word if word in ("between", "and") else word.capitalize() for word in first.split()).replace(" between ", ", between ")


def parse(rows: list[dict], now) -> list[EventItem]:
    first_day, last_day = window(now)
    items = {}
    for row in rows:
        name, kind = clean_text(row.get("event_name")), str(row.get("event_type") or "")
        location, day = clean_text(row.get("event_location"), 2000), str(row.get("start_date_time") or "")[:10]
        starts_at = new_york_time(row.get("start_date_time"))
        if not name or not location or not row.get("event_id") or starts_at is None or is_routine(name, kind) or CANCELLED.search(name):
            continue
        if not first_day.isoformat() <= day <= last_day.isoformat():
            continue
        if NEW_YEARS_EVE.search(name) and not day.endswith("12-31"):
            continue  # the days before are for building it up
        ends_at = new_york_time(row.get("end_date_time"))
        borough = str(row.get("event_borough") or "")
        item = EventItem(
            source=NAME, source_id=f"{row['event_id']}:{day}", title=readable_name(name), category=category_of(name, kind),
            day=type(first_day).fromisoformat(day),
            # A permit "from midnight" only says which day it is.
            starts_at=None if str(row["start_date_time"])[11:16] in ("00:00", "00:01") else starts_at,
            ends_at=ends_at if ends_at and starts_at < ends_at < starts_at + timedelta(hours=24) else None,
            place=clean_text(place_name(location)), borough=borough if borough in BOROUGHS else "",
            permit_hours=True, location_text=location,
            area_ids=tuple(part.strip() for part in str(row.get("cemsid") or "").split(",") if part.strip().isdigit() and int(part) > 0),  # "0" means none
        )
        items.setdefault((row["event_id"], day, plain(name)), item)
    days = Counter(series for series, _ in {(item.series, item.day) for item in items.values()})
    for item in items.values():
        item.quiet = days[item.series] >= ONGOING_DAYS and item.category != "market"
    return list(items.values())


def fetch(get_json, now) -> list[EventItem]:
    first_day, last_day = window(now)
    skip = ",".join(f"'{kind}'" for kind in ROUTINE_TYPES)
    where = (f"start_date_time >= '{first_day}T00:00:00' AND start_date_time <= '{last_day}T23:59:59' "
             f"AND event_type NOT IN ({skip})")
    return parse(get_json(URL, {"$select": FIELDS, "$where": where, "$order": "event_id,start_date_time", "$limit": MAX_ROWS}), now)
