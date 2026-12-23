"""The city's 50 priority bus corridors: names, ends, status and lines.

The list comes from "Next Stop: Fast Buses, Better Service" (NYC DOT and MTA, July 2026). The
data file is made once by scripts/build_corridors.py, which explains how we read the plan.
"""

import json
from functools import lru_cache
from pathlib import Path

DATA = Path(__file__).with_name("data") / "corridors.json"
SPEEDS = Path(__file__).with_name("data") / "corridor-speeds.json"
PLAN = {
    "title": "Next Stop: Fast Buses, Better Service",
    "by": "NYC DOT and MTA",
    "date": "July 2026",
    "url": "https://www.nyc.gov/html/dot/downloads/pdf/next-stop-fast-buses-better-service.pdf",
    "list_page": 19,
    "projects_pages": "21 to 24",
}
GOAL_PERCENT = 20  # the plan's goal: speeds up by 20%. It names no starting speed and no deadline.
BOROUGHS = {"MN": "Manhattan", "BX": "Bronx", "BK": "Brooklyn", "QN": "Queens", "SI": "Staten Island"}
ENDS_FROM_MAP = "ends read from the map, approximate"
# The state's speed data has no stretch on these two, so there's nothing official to compare.
NO_OFFICIAL_DATA = {36, 45}


@lru_cache(maxsize=1)
def all_corridors() -> list[dict]:
    """The 50 corridors in the plan's order. Don't change the result: it's shared."""
    return json.loads(DATA.read_text("utf-8"))


@lru_cache(maxsize=1)
def official_speeds() -> dict:
    """The comparison made by scripts/build_corridor_speeds.py. Don't change the result either."""
    return json.loads(SPEEDS.read_text("utf-8"))


def corridor(number: int) -> dict | None:
    return next((c for c in all_corridors() if c["id"] == number), None)


def project_status(c: dict) -> str:
    return "one of the 28 ongoing projects" if c["ongoing"] else "no project announced yet"


def borough_names(c: dict) -> str:
    return " and ".join(BOROUGHS[code] for code in c["boroughs"])
