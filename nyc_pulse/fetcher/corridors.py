"""Speeds on the 50 priority corridors, from two sources that never get mixed:

    our own     every 30 seconds, from the live buses: one row per corridor per hour
    official    when the state publishes a new month: next to the same month a year earlier

The official months up to the end of buses/data/corridor-speeds.json come with the code. This
adds newer ones: 120 small requests, one or two per minute, so nothing else has to wait.
"""

import logging
from datetime import datetime, timedelta

import requests
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from nyc_pulse.buses import speeds
from nyc_pulse.buses.corridors import all_corridors, official_speeds
from nyc_pulse.buses.measure import CorridorPaper, Driven, add_up
from nyc_pulse.buses.names import is_express
from nyc_pulse.buses.paths import Path, unpack
from nyc_pulse.config import USER_AGENT
from nyc_pulse.db import BusPattern, CorridorMonth, CorridorSpeed
from nyc_pulse.fetcher.store import upsert
from nyc_pulse.thresholds import CORRIDOR_SPEEDS_KEEP_DAYS

LOOK_AGAIN = timedelta(days=1)  # the state adds a month about 12 days after it ended
AFTER_A_FAILURE = timedelta(minutes=30)
REQUESTS_PER_TURN = 2
LAST_PAIR = "2027-07"  # after this, "a year earlier" is after the plan too: no longer before and now

log = logging.getLogger("nyc_pulse.fetcher.corridors")


class OwnSpeeds:
    """Adds every step of every bus to its corridor's hour. The bus thread calls this."""

    def __init__(self):
        self.paper = CorridorPaper(all_corridors())
        self.zones: dict[int, list] = {}  # bus path -> its zones. Path numbers are never used twice.
        self.hour: datetime | None = None
        self.totals: dict[int, Driven] = {}

    def __call__(self, session: Session, steps: list, now: datetime) -> None:
        self._learn(session, {step.pattern for step in steps} - self.zones.keys())
        self._open_hour(session, now.replace(minute=0, second=0, microsecond=0))
        fresh = add_up(steps, lambda pattern: self.zones.get(pattern, ()))
        for number, driven in fresh.items():
            sofar = self.totals.setdefault(number, Driven())
            sofar.meters += driven.meters
            sofar.seconds += driven.seconds
            sofar.steps += driven.steps
        rows = [{"corridor": n, "hour_start": self.hour, "meters": round(d.meters, 1), "seconds": round(d.seconds, 1), "steps": d.steps}
                for n, d in self.totals.items() if n in fresh]
        if rows:
            upsert(session, CorridorSpeed, rows, key=["corridor", "hour_start"])
            session.commit()

    def _learn(self, session: Session, patterns: set[int]) -> None:
        patterns = sorted(patterns)
        for i in range(0, len(patterns), 500):
            for row in session.scalars(select(BusPattern).where(BusPattern.id.in_(patterns[i : i + 500]))):
                self.zones[row.id] = [] if is_express(row.route) else self.paper.zones(Path(unpack(row.coords), None, row.meters))

    def _open_hour(self, session: Session, hour: datetime) -> None:
        if hour == self.hour:
            return
        rows = session.scalars(select(CorridorSpeed).where(CorridorSpeed.hour_start == hour))  # after a restart: carry on
        self.hour, self.totals = hour, {r.corridor: Driven(r.meters, r.seconds, r.steps) for r in rows}


def delete_old_corridor_speeds(session: Session, now: datetime) -> int:
    deleted = session.execute(delete(CorridorSpeed).where(CorridorSpeed.hour_start < now - timedelta(days=CORRIDOR_SPEEDS_KEEP_DAYS))).rowcount
    session.commit()
    return deleted


# --- new official months -------------------------------------------------------------------


def ask_state(params: dict) -> str:
    response = requests.get(speeds.DATASET, params=params, headers={"User-Agent": USER_AGENT}, timeout=60)
    response.raise_for_status()
    return response.text


def next_month(month: str) -> str:
    year, number = int(month[:4]), int(month[5:])
    return f"{year + number // 12}-{number % 12 + 1:02}"


class NewMonths:
    """The job: once a day, is there a new month? If so, collect it a little at a time."""

    def __init__(self, ask=ask_state):
        self.ask = ask
        self.next_look: datetime | None = None
        self.month = ""
        self.todo: list[tuple] = []
        self.rows: dict[int, list] = {}

    def __call__(self, session: Session, now: datetime) -> str | None:
        if self.next_look and now < self.next_look:
            return None
        self.next_look = now + AFTER_A_FAILURE  # only counts if something below goes wrong
        note = self._turn(session)
        self.next_look = now if self.todo or note else now + LOOK_AGAIN
        return note

    def _turn(self, session: Session) -> str | None:
        if not self.todo:
            month = next_month(max(official_speeds()["newest"], session.scalar(select(func.max(CorridorMonth.month))) or ""))
            year, number = int(month[:4]), int(month[5:])
            # The last weekday and hour we'd need: when that's there, the month is there.
            if month > LAST_PAIR or len(self.ask(speeds.query(year, number, "Friday", 18)).splitlines()) < 100:
                return None
            self.month, self.rows = month, {year: [], year - 1: []}
            self.todo = [(y, number, day, hour) for y in (year - 1, year) for day in speeds.DAYS for hour in speeds.HOURS]
        wanted = {tuple(s) for c in official_speeds()["corridors"].values() for s in c["stretches"]}
        for job in list(self.todo[:REQUESTS_PER_TURN]):
            found = speeds.read_rows(self.ask(speeds.query(*job)))
            self.rows[job[0]] += [row for row in found if row.stretch in wanted]
            self.todo.remove(job)
        return None if self.todo else self._save(session)

    def _save(self, session: Session) -> str | None:
        year, number = int(self.month[:4]), int(self.month[5:])
        pairs = speeds.pair_month(self.rows[year - 1], self.rows[year], speeds.holiday_weekdays(number, (year - 1, year)))
        rows = []
        for corridor, c in official_speeds()["corridors"].items():
            pair = speeds.total([pairs[tuple(s)] for s in c["stretches"] if tuple(s) in pairs])
            if pair.cells:
                rows.append({"corridor": int(corridor), "month": self.month, "before": round(pair.before, 3), "now": round(pair.now, 3),
                             "trips_before": pair.trips_before, "trips_now": pair.trips_now})
        self.rows = {}
        if not rows:
            return None
        upsert(session, CorridorMonth, rows, key=["corridor", "month"])
        session.commit()
        return f"official bus speeds: {self.month}"
