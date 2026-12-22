"""From a permit's location text to a point on the map, using official city data only.

    parks and plazas   the permit names its "permit area" by number (cemsid), and NYC Parks
                       publishes the outline of every area: "Parks Permit Areas" (c5vm-g2dk)
    streets            "MADISON AVENUE between EAST 63 STREET and EAST 64 STREET": we find
                       both crossings in the city's street map (Centerline, inkn-q76z) and
                       take the point halfway

If either crossing isn't really there, or an area is too big to say where in it you
should go, the answer is None: the event is listed without a pin. We never guess.
Answers are remembered in the event_places table, so a place is looked up only once.
"""

import hashlib
import math
import re
from dataclasses import dataclass

from nyc_pulse.events.model import plain

AREAS_URL = "https://data.cityofnewyork.us/resource/c5vm-g2dk.json"
STREETS_URL = "https://data.cityofnewyork.us/resource/inkn-q76z.json"
BOROUGH_CODES = {"Manhattan": "1", "Bronx": "2", "Brooklyn": "3", "Queens": "4", "Staten Island": "5"}
BOROUGH_NAMES = {code: name for name, code in BOROUGH_CODES.items()}

MAX_AREA_ACRES = 60  # bigger than this, "somewhere in the park" is no place to send people
SAME_CORNER_METERS = 25  # two streets meet when their ends are this close
LONGEST_BLOCK_METERS = 900

Point = tuple[float, float]  # lat, lon


@dataclass(frozen=True)
class Street:
    on: str
    start: str
    end: str


def lookup_key(borough: str, area_ids: tuple[str, ...], text: str) -> str:
    return hashlib.sha1(f"{borough}|{','.join(area_ids)}|{text}".encode()).hexdigest()


def meters(a: Point, b: Point) -> float:
    x = (a[1] - b[1]) * 111_320 * math.cos(math.radians((a[0] + b[0]) / 2))
    return math.hypot(x, (a[0] - b[0]) * 110_540)


# --- permit areas (outlines) ------------------------------------------------------------------


def inside(point: Point, ring: list) -> bool:
    lat, lon = point
    result = False
    for (x1, y1), (x2, y2) in zip(ring, ring[1:]):
        if (y1 > lat) != (y2 > lat) and lon < (x2 - x1) * (lat - y1) / (y2 - y1) + x1:
            result = not result
    return result


def middle_of(shape: dict) -> Point | None:
    """The center of the biggest part of an outline; for a bent shape whose center falls
    outside it (an L or a ring), the corner closest to that center."""
    best = None
    for polygon in shape.get("coordinates") or []:
        ring = polygon[0]
        x0, y0 = ring[0][:2]  # measured from the first corner, to keep the numbers precise
        twice_area = x_sum = y_sum = 0.0
        for (x1, y1), (x2, y2) in zip(ring, ring[1:]):
            cross = (x1 - x0) * (y2 - y0) - (x2 - x0) * (y1 - y0)
            twice_area += cross
            x_sum += (x1 + x2 - 2 * x0) * cross
            y_sum += (y1 + y2 - 2 * y0) * cross
        if twice_area and (best is None or abs(twice_area) > best[0]):
            best = (abs(twice_area), (y0 + y_sum / (3 * twice_area), x0 + x_sum / (3 * twice_area)), ring)
    if best is None:
        return None
    _, center, ring = best
    return center if inside(center, ring) else min(((y, x) for x, y in ring), key=lambda corner: meters(corner, center))


def find_areas(area_ids: set[str], get_json) -> dict[str, tuple[list[str], Point]]:
    """{area number: (the names it goes by, point)}"""
    found = {}
    wanted = sorted(area_ids)
    for start in range(0, len(wanted), 50):
        ids = ",".join(f"'{area_id}'" for area_id in wanted[start : start + 50])
        rows = get_json(AREAS_URL, {"$select": "cemsid,name,propertyname,subpropertyname,acres,multipolygon", "$where": f"cemsid in ({ids})", "$limit": 500})
        for row in rows:
            point = middle_of(row.get("multipolygon") or {})
            if point and float(row.get("acres") or 0) <= MAX_AREA_ACRES:
                found[str(row["cemsid"])] = ([plain(str(row.get(field) or "")) for field in ("name", "propertyname", "subpropertyname")], point)
    return found


# --- streets ----------------------------------------------------------------------------------

SHORT = {"STREET": "ST", "AVENUE": "AVE", "ROAD": "RD", "BOULEVARD": "BLVD", "PLACE": "PL", "PARKWAY": "PKWY", "DRIVE": "DR",
         "LANE": "LN", "COURT": "CT", "TERRACE": "TER", "PLAZA": "PLZ", "SQUARE": "SQ", "EAST": "E", "WEST": "W", "NORTH": "N",
         "SOUTH": "S", "FT": "FORT", "AV": "AVE", "EXPRESSWAY": "EXPY", "HIGHWAY": "HWY"}
NUMBERS = {"FIRST": "1", "SECOND": "2", "THIRD": "3", "FOURTH": "4", "FIFTH": "5", "SIXTH": "6", "SEVENTH": "7", "EIGHTH": "8",
           "NINTH": "9", "TENTH": "10", "ELEVENTH": "11", "TWELFTH": "12"}
DIRECTIONS = ("EAST", "WEST", "NORTH", "SOUTH")
BETWEEN = re.compile(r"(?:^|[,:)]\s*)([^,:()]+?)\s+between\s+([^,]+?)\s+and\s+([^,]+?)\s*(?=,|$)", re.I)


def street_name(text: str) -> str:
    """Any spelling -> the city's own short one: "EAST   63 STREET" -> "E 63 ST"."""
    words = re.sub(r"[^A-Z0-9 ]", " ", text.upper()).split()
    words = [NUMBERS.get(word, re.sub(r"^(\d+)(ST|ND|RD|TH)$", r"\1", word)) for word in words]
    if not words:
        return ""
    # Only the ends are shortened: "COURT STREET" is "COURT ST", not "CT ST", and
    # "MOUNT MORRIS PARK WEST" is "MOUNT MORRIS PARK W".
    if words[0] in DIRECTIONS or words[0] in ("FT", "AVENUE"):
        words[0] = SHORT[words[0]]
    last = len(words) - 1
    if last > 0 and words[last] in DIRECTIONS:
        words[last] = SHORT[words[last]]
        last -= 1
    if last > 0:
        words[last] = SHORT.get(words[last], words[last])
    return " ".join(words)


def spellings(name: str) -> set[str]:
    """How the street map may write it: it has two spaces after a leading E/W/N/S."""
    first, _, rest = name.partition(" ")
    return {name, f"{first}  {rest}"} if first in ("E", "W", "N", "S") and rest else {name}


def streets_in(text: str) -> list[Street]:
    return [Street(*(street_name(part) for part in match)) for match in BETWEEN.findall(text)]


def corner_points(streets: dict[str, list[list[Point]]], one: str, other: str) -> list[Point]:
    """Every place where the two streets really meet."""
    ends = [[end for line in streets.get(name, []) for end in (line[0], line[-1])] for name in (one, other)]
    return [a for a in dict.fromkeys(ends[0]) if any(meters(a, b) <= SAME_CORNER_METERS for b in ends[1])]


def block_middle(street: Street, streets: dict[str, list[list[Point]]]) -> Point | None:
    starts = corner_points(streets, street.on, street.start)
    ends = corner_points(streets, street.on, street.end)
    if "DEAD END" in (street.start, street.end):
        # Only one crossing exists, and that's the corner you'd walk to.
        corners = starts or ends
        return corners[0] if len(corners) == 1 else None
    pairs = [(meters(a, b), a, b) for a in starts for b in ends]
    if not pairs:
        return None
    length, a, b = min(pairs)
    return ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2) if length <= LONGEST_BLOCK_METERS else None


def load_streets(borough: str, names: set[str], get_json) -> dict[str, list[list[Point]]]:
    """The pieces of each street in one borough, from the city's street map."""
    streets: dict[str, list[list[Point]]] = {}
    wanted = sorted({spelling for name in names for spelling in spellings(name)} - {"DEAD END"})
    for start in range(0, len(wanted), 40):
        quoted = ",".join(f"'{name}'" for name in wanted[start : start + 40])  # letters, digits and spaces only
        rows = get_json(STREETS_URL, {
            "$select": "full_street_name,the_geom", "$limit": 10000,
            "$where": f"boroughcode='{BOROUGH_CODES[borough]}' AND full_street_name in ({quoted})",
        })
        for row in rows:
            for line in (row.get("the_geom") or {}).get("coordinates") or []:
                points = [(lat, lon) for lon, lat, *_ in line]
                if points:
                    streets.setdefault(" ".join(row["full_street_name"].split()), []).append(points)
    return streets


# --- all together -----------------------------------------------------------------------------


def find_places(wanted: dict[str, tuple[str, tuple[str, ...], str]], get_json) -> dict[str, Point | None]:
    """{key: (borough, area ids, location text)} -> {key: point, or None if we can't be sure}."""
    areas = find_areas({area for _, area_ids, _ in wanted.values() for area in area_ids}, get_json)
    found: dict[str, Point | None] = {}
    by_borough: dict[str, dict[str, list[Street]]] = {}
    for key, (borough, area_ids, text) in wanted.items():
        # The text must name the same area or park as the number, or we don't trust it.
        found[key] = next((areas[a][1] for a in area_ids if a in areas and any(n and n in plain(text) for n in areas[a][0])), None)
        blocks = streets_in(text)
        if found[key] is None and blocks and borough in BOROUGH_CODES:
            by_borough.setdefault(borough, {})[key] = blocks
    for borough, places in by_borough.items():
        names = {name for blocks in places.values() for block in blocks[:3] for name in (block.on, block.start, block.end)}
        streets = load_streets(borough, names, get_json)
        for key, blocks in places.items():
            found[key] = next((point for block in blocks[:3] if (point := block_middle(block, streets))), None)
    return found


def borough_at(point: Point, get_json) -> str:
    """Which borough a point is in: ask the street map for the closest street."""
    lat, lon = point
    for radius in (150, 600):
        rows = get_json(STREETS_URL, {"$select": "boroughcode", "$limit": 1,
                                      "$where": f"within_circle(the_geom, {lat:.6f}, {lon:.6f}, {radius})"})
        if rows:
            return BOROUGH_NAMES.get(str(rows[0].get("boroughcode")), "")
    return ""
