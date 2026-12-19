"""The subway lines we show, which MTA feed carries each one, and our own badges.

Badge colors are our own palette, one color per line group. They are not the
official MTA colors, and the badges are rounded squares, not MTA bullets.
"""

from dataclasses import dataclass

# The MTA splits the subway into 8 GTFS-realtime feeds, one per group of lines.
FEED_URL_BASE = "https://api-endpoint.mta.info/Dataservice/mtagtfsfeeds/nyct%2F"
FEEDS = {
    "gtfs": FEED_URL_BASE + "gtfs",  # 1 2 3 4 5 6 7 and the 42 St shuttle
    "gtfs-ace": FEED_URL_BASE + "gtfs-ace",  # A C E and the Rockaway shuttle
    "gtfs-bdfm": FEED_URL_BASE + "gtfs-bdfm",  # B D F M and the Franklin Av shuttle
    "gtfs-g": FEED_URL_BASE + "gtfs-g",
    "gtfs-jz": FEED_URL_BASE + "gtfs-jz",
    "gtfs-nqrw": FEED_URL_BASE + "gtfs-nqrw",
    "gtfs-l": FEED_URL_BASE + "gtfs-l",
    "gtfs-si": FEED_URL_BASE + "gtfs-si",  # Staten Island Railway
}


@dataclass(frozen=True)
class Line:
    route_id: str  # the id used in the feed, e.g. "A" or "GS"
    label: str  # what we print in the badge
    name: str  # a short description for the board
    color: str  # badge background
    text_color: str  # badge text
    feed: str  # key in FEEDS


# Our own palette: one color per group of lines that share a trunk.
_RED, _GREEN, _PURPLE = "#d9463b", "#2f9e5b", "#9b5fc0"
_BLUE, _ORANGE, _LIME = "#3d6fd1", "#e98a1f", "#86b83a"
_BROWN, _GREY, _YELLOW = "#9a6b3f", "#7d858c", "#e8c22c"
_WHITE, _BLACK = "#ffffff", "#111111"

LINES = [
    Line("1", "1", "Broadway-7 Av local", _RED, _WHITE, "gtfs"),
    Line("2", "2", "7 Av express", _RED, _WHITE, "gtfs"),
    Line("3", "3", "7 Av express", _RED, _WHITE, "gtfs"),
    Line("4", "4", "Lexington Av express", _GREEN, _WHITE, "gtfs"),
    Line("5", "5", "Lexington Av express", _GREEN, _WHITE, "gtfs"),
    Line("6", "6", "Lexington Av local", _GREEN, _WHITE, "gtfs"),
    Line("7", "7", "Flushing", _PURPLE, _WHITE, "gtfs"),
    Line("A", "A", "8 Av express", _BLUE, _WHITE, "gtfs-ace"),
    Line("C", "C", "8 Av local", _BLUE, _WHITE, "gtfs-ace"),
    Line("E", "E", "8 Av local", _BLUE, _WHITE, "gtfs-ace"),
    Line("B", "B", "6 Av express", _ORANGE, _BLACK, "gtfs-bdfm"),
    Line("D", "D", "6 Av express", _ORANGE, _BLACK, "gtfs-bdfm"),
    Line("F", "F", "6 Av local", _ORANGE, _BLACK, "gtfs-bdfm"),
    Line("M", "M", "6 Av local", _ORANGE, _BLACK, "gtfs-bdfm"),
    Line("G", "G", "Brooklyn-Queens crosstown", _LIME, _BLACK, "gtfs-g"),
    Line("J", "J", "Nassau St", _BROWN, _WHITE, "gtfs-jz"),
    Line("Z", "Z", "Nassau St express", _BROWN, _WHITE, "gtfs-jz"),
    Line("L", "L", "14 St-Canarsie", _GREY, _WHITE, "gtfs-l"),
    Line("N", "N", "Broadway express", _YELLOW, _BLACK, "gtfs-nqrw"),
    Line("Q", "Q", "Broadway express", _YELLOW, _BLACK, "gtfs-nqrw"),
    Line("R", "R", "Broadway local", _YELLOW, _BLACK, "gtfs-nqrw"),
    Line("W", "W", "Broadway local", _YELLOW, _BLACK, "gtfs-nqrw"),
    Line("GS", "S", "42 St shuttle", _GREY, _WHITE, "gtfs"),
    Line("FS", "S", "Franklin Av shuttle", _GREY, _WHITE, "gtfs-bdfm"),
    Line("H", "S", "Rockaway Park shuttle", _GREY, _WHITE, "gtfs-ace"),
    Line("SI", "SIR", "Staten Island Railway", _BLUE, _WHITE, "gtfs-si"),
]

LINES_BY_ID = {line.route_id: line for line in LINES}

# Some trips use a variant route id for "diamond" express runs (e.g. 6X).
# We count those under their normal line so the board stays simple.
ROUTE_ALIASES = {"5X": "5", "6X": "6", "7X": "7", "FX": "F", "SS": "SI"}


def line_for_route(route_id: str) -> str:
    """Turn a feed route id into one of our line ids (e.g. '6X' -> '6')."""
    return ROUTE_ALIASES.get(route_id, route_id)
