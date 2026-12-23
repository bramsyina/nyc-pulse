"""Everything the site shows about a corridor, put together in one place.

Two kinds of speeds, and they stay apart: the official comparison (the state's data) and our own
measurement of right now. Both are described in words here, so the map, the pages and the CSV
all say the same thing.
"""

from dataclasses import dataclass
from datetime import date, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from nyc_pulse.buses.corridors import (
    ENDS_FROM_MAP,
    GOAL_PERCENT,
    all_corridors,
    borough_names,
    corridor,
    official_speeds,
    project_status,
)
from nyc_pulse.buses.measure import mph
from nyc_pulse.buses.speeds import COMPARE_MONTHS, Pair
from nyc_pulse.config import NEW_YORK
from nyc_pulse.db import CorridorMonth, CorridorSpeed, SourceData
from nyc_pulse.fetcher.buses import LIVE
from nyc_pulse.thresholds import BUS_NOT_LIVE_AFTER

MIN_OWN_SECONDS = 600  # ten bus-minutes: with less, one bus at a red light decides the speed
NO_DATA = "no official speed data"
TOO_EARLY = "too early to tell"
WHY = {
    "no data": "The state times buses between stops that are often a mile apart. No such stretch fits this corridor.",
    "too little covered": "Too little of this corridor is timed in both years for a fair comparison. That can happen when routes or timing stops change.",
    "too early": "There aren't enough months with enough bus trips in both years yet.",
}
MONTH_NAMES = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"]


@dataclass
class OwnSpeed:
    """Our own measurement of the last hour or two."""

    mph: float
    bus_minutes: int
    since: datetime


@dataclass
class View:
    """One corridor, ready to show."""

    id: int
    name: str
    boroughs: str
    codes: list[str]
    start: str
    end: str
    approximate: bool
    status: str
    finished: dict | None
    rapid: bool
    note: str
    state: str  # ok, or why there's no number
    verdict: str  # faster, slower, no clear change, too early to tell, no official speed data
    why: str
    before: float | None = None
    now: float | None = None
    change: float | None = None
    goal: float | None = None  # 20% above the speed before
    trips_before: int = 0
    trips_now: int = 0
    covered: float = 0.0
    partly: bool = False
    stretches: int = 0
    earlier: float | None = None  # the change in the months before the plan
    context: float | None = None  # the change on the borough's other streets
    own: OwnSpeed | None = None

    @property
    def route_text(self) -> str:
        return f"{self.start} to {self.end}"

    @property
    def ends_text(self) -> str:
        return ENDS_FROM_MAP if self.approximate else "ends named in the plan"

    @property
    def finished_text(self) -> str:
        """What exactly the city announced: sometimes that's only a part of the corridor."""
        if not self.finished:
            return ""
        day = date.fromisoformat(self.finished["date"])
        return f"The city announced {self.finished['what']} as finished on {day:%B} {day.day}, {day.year}"

    @property
    def place_in(self) -> str:
        return " and ".join("the Bronx" if name == "Bronx" else name for name in self.boroughs.split(" and "))


def percent(value: float | None) -> str:
    """"+3.1%", with a real minus sign."""
    if value is None:
        return "--"
    text = f"{value:+.1f}%".replace("-", "\N{MINUS SIGN}")
    return "0.0%" if text[1:] == "0.0%" else text


def _change(numbers: dict | None) -> float | None:
    return (numbers["now"] / numbers["before"] - 1) * 100 if numbers and numbers["before"] else None


def elsewhere(codes: list[str]) -> Pair:
    """The same comparison on all other local bus streets of these boroughs, added up."""
    result = Pair()
    for code in codes:
        e = official_speeds()["elsewhere"][code]
        result = result.plus(Pair(e["miles"], e["miles"] / e["before"] * 60, e["miles"] / e["now"] * 60, e["trips_before"], e["trips_now"], e["cells"]))
    return result


def view(c: dict, own: OwnSpeed | None = None) -> View:
    s = official_speeds()["corridors"][str(c["id"])]
    result = View(
        id=c["id"], name=c["name"], boroughs=borough_names(c), codes=c["boroughs"], start=c["from"], end=c["to"],
        approximate=c["ends"] == "map", status=project_status(c), finished=c["finished"], rapid=c["rapid"], note=c["note"],
        state=s["state"], verdict=NO_DATA if s["state"] == "no data" else TOO_EARLY, why=WHY.get(s["state"], ""),
        covered=s["covered"], partly=s["partly"], stretches=len(s["stretches"]), trips_before=s["trips_before"], trips_now=s["trips_now"], own=own)
    if s["state"] == "ok":
        result.verdict = s["direction"]
        result.before, result.now, result.change = s["before"], s["now"], _change(s)
        result.goal = s["before"] * (1 + GOAL_PERCENT / 100)
        result.earlier = _change(s["earlier"])
        result.context = elsewhere(c["boroughs"]).change
    return result


def own_speeds(session: Session, now: datetime) -> dict[int, OwnSpeed]:
    """Speeds since the start of the previous hour. Nothing when the live buses aren't live."""
    live = session.get(SourceData, LIVE)
    if live is None or live.fetched_at is None or now - live.fetched_at > BUS_NOT_LIVE_AFTER:
        return {}
    since = now.replace(minute=0, second=0, microsecond=0) - timedelta(hours=1)
    sums: dict[int, list] = {}
    for row in session.scalars(select(CorridorSpeed).where(CorridorSpeed.hour_start >= since)):
        total = sums.setdefault(row.corridor, [0.0, 0.0, row.hour_start])
        total[0] += row.meters
        total[1] += row.seconds
        total[2] = min(total[2], row.hour_start)
    return {number: OwnSpeed(mph(meters, seconds), round(seconds / 60), start)
            for number, (meters, seconds, start) in sums.items() if seconds >= MIN_OWN_SECONDS}


def all_views(session: Session, now: datetime) -> list[View]:
    own = own_speeds(session, now)
    return [view(c, own.get(c["id"])) for c in all_corridors()]


def one_view(session: Session, number: int, now: datetime) -> View | None:
    c = corridor(number)
    return view(c, own_speeds(session, now).get(number)) if c else None


# --- month by month ------------------------------------------------------------------


@dataclass
class Month:
    label: str  # "Nov"
    name: str  # "November"
    year: int  # of the newer number
    before: float
    now: float
    trips_before: int
    trips_now: int
    compared: bool  # one of the months in the comparison


def months(session: Session, number: int) -> list[Month]:
    """Each month next to the same month a year earlier: from our file, and newer ones from the database."""
    speeds = official_speeds()
    if speeds["corridors"][str(number)]["state"] != "ok":
        return []
    year = int(speeds["newest"][:4])
    found = [(year, int(m), n) for m, n in speeds["corridors"][str(number)]["months"].items()]
    for row in session.scalars(select(CorridorMonth).where(CorridorMonth.corridor == number).order_by(CorridorMonth.month)):
        found.append((int(row.month[:4]), int(row.month[5:]), {"before": row.before, "now": row.now, "trips_before": row.trips_before, "trips_now": row.trips_now}))
    return [Month(MONTH_NAMES[m - 1][:3], MONTH_NAMES[m - 1], y, n["before"], n["now"], n["trips_before"], n["trips_now"],
                  y == year and m in COMPARE_MONTHS) for y, m, n in found]


def newest_month(session: Session) -> str:
    """"November 2026": the newest official month we have."""
    newest = max([official_speeds()["newest"], *session.scalars(select(CorridorMonth.month).order_by(CorridorMonth.month.desc()).limit(1))])
    return f"{MONTH_NAMES[int(newest[5:]) - 1]} {newest[:4]}"


def hour_text(moment: datetime) -> str:
    """"1 PM", New York time."""
    return moment.astimezone(NEW_YORK).strftime("%I %p").lstrip("0")
