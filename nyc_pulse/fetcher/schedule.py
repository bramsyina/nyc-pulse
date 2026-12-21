"""The "normal" gap from the MTA timetable (static GTFS).

The MTA publishes its full subway timetable as a zip of CSV files. We download
it, work out the scheduled gap for every line, direction and hour of the week,
store that small table (about 9,000 rows) and throw the zip away.

How: for every platform we sort the scheduled arrivals of each line and take
the time between neighbours, exactly like we do for the live data. Each gap
is counted in the hour (New York time) of the later train. The median over all
platforms of a line is that hour's normal gap.

The same download also gives the map its stations, track and routing (see
map_data.py), so both are refreshed together.

Run it by hand with:  python -m nyc_pulse.fetcher.schedule
The fetcher also runs it when either is missing or a week old.
"""

import csv
import io
import statistics
import tempfile
import zipfile
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import requests
from sqlalchemy import delete, func, insert, select
from sqlalchemy.orm import Session

from nyc_pulse import thresholds
from nyc_pulse.config import NEW_YORK
from nyc_pulse.db import MapLayer, ScheduledGap
from nyc_pulse.fetcher.map_data import MAP_LAYER_NAMES, build_map_data, save_map_layers
from nyc_pulse.lines import line_for_route

STATIC_GTFS_URL = "https://rrgtfsfeeds.s3.amazonaws.com/gtfs_subway.zip"
DOWNLOAD_TIMEOUT_SECONDS = 120

WEEKDAY_COLUMNS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
DIRECTION_BY_ID = {"0": "N", "1": "S"}  # NYCT: 0 = northbound, 1 = southbound


def parse_clock(text: str) -> int:
    """GTFS time "25:30:00" -> seconds after the service day's midnight.

    Hours can go past 24: a train at 1:30 AM that belongs to yesterday's
    timetable is written as 25:30:00.
    """
    hours, minutes, seconds = (int(part) for part in text.split(":"))
    return hours * 3600 + minutes * 60 + seconds


def _read_csv(archive: zipfile.ZipFile, name: str):
    with archive.open(name) as raw:
        yield from csv.DictReader(io.TextIOWrapper(raw, encoding="utf-8-sig"))


def service_weekdays(archive: zipfile.ZipFile, today: date) -> dict[str, list[int]]:
    """Which weekdays (0 = Monday) each timetable runs, e.g. {"Saturday": [5]}.

    Only timetables valid today count; holidays (calendar_dates.txt) are left
    out on purpose, since "normal" means a normal week.
    """
    rows = list(_read_csv(archive, "calendar.txt"))
    current = [r for r in rows if r["start_date"] <= today.strftime("%Y%m%d") <= r["end_date"]]
    return {
        row["service_id"]: [day for day, column in enumerate(WEEKDAY_COLUMNS) if row[column] == "1"]
        for row in (current or rows)
    }


def scheduled_gaps_from_zip(zip_path: Path, today: date) -> tuple[str, list[dict]]:
    """Read the timetable zip; return its version and one row per line/direction/hour."""
    with zipfile.ZipFile(zip_path) as archive:
        weekdays = service_weekdays(archive, today)
        feed_version = next(_read_csv(archive, "feed_info.txt"), {}).get("feed_version", "unknown")

        trips = {}
        for row in _read_csv(archive, "trips.txt"):
            if row["service_id"] in weekdays and row["direction_id"] in DIRECTION_BY_ID:
                trips[row["trip_id"]] = (row["service_id"], line_for_route(row["route_id"]), DIRECTION_BY_ID[row["direction_id"]])

        # (timetable, line, direction, platform) -> scheduled arrival times
        times = defaultdict(list)
        for row in _read_csv(archive, "stop_times.txt"):
            trip = trips.get(row["trip_id"])
            if trip is not None:
                times[(*trip, row["stop_id"])].append(parse_clock(row["arrival_time"] or row["departure_time"]))

    gaps = defaultdict(list)  # (line, direction, hour of week) -> gaps in seconds
    min_gap = thresholds.MIN_REAL_GAP.total_seconds()
    for (service_id, line, direction, _platform), arrivals in times.items():
        arrivals.sort()
        for earlier, later in zip(arrivals, arrivals[1:]):
            if later - earlier < min_gap:
                continue
            day_offset, hour = divmod(later // 3600, 24)  # 25:30 is 1 AM the next day
            for weekday in weekdays[service_id]:
                how = ((weekday + day_offset) % 7) * 24 + hour
                gaps[(line, direction, how)].append(later - earlier)

    rows = [
        {
            "line": line,
            "direction": direction,
            "hour_of_week": how,
            "gap_seconds": float(statistics.median(values)),
            "trains": len(values),
        }
        for (line, direction, how), values in gaps.items()
    ]
    return feed_version, rows


def download_static_gtfs(target: Path) -> Path:
    """Stream the timetable zip to disk (about 6 MB)."""
    with requests.get(STATIC_GTFS_URL, timeout=DOWNLOAD_TIMEOUT_SECONDS, stream=True) as response:
        response.raise_for_status()
        with open(target, "wb") as file:
            for chunk in response.iter_content(chunk_size=1 << 16):
                file.write(chunk)
    return target


def save_scheduled_gaps(session: Session, feed_version: str, rows: list[dict], now: datetime) -> None:
    """Replace the whole table in one transaction, so readers never see it half-filled."""
    session.execute(delete(ScheduledGap))
    if rows:
        session.execute(insert(ScheduledGap), [{**row, "feed_version": feed_version, "computed_at": now} for row in rows])
    session.commit()


def refresh_schedule(session: Session, now: datetime, force: bool = False) -> str | None:
    """Download the timetable and recompute the normal gaps and the map data,
    if either is missing or a week old.

    Returns a short status for the fetcher's log line, or None if nothing was needed.
    """
    # Both tables are written together, so the map layers' time tells when we
    # last refreshed (an older install has gaps but no map data yet).
    count, last = session.execute(select(func.count(), func.min(MapLayer.computed_at))).one()
    fresh = last is not None and now - last < timedelta(days=thresholds.SCHEDULE_REFRESH_DAYS)
    if not force and fresh and count == len(MAP_LAYER_NAMES):
        return None
    with tempfile.TemporaryDirectory() as folder:
        zip_path = download_static_gtfs(Path(folder) / "gtfs_subway.zip")
        feed_version, rows = scheduled_gaps_from_zip(zip_path, now.astimezone(NEW_YORK).date())
        map_data = build_map_data(zip_path)
    save_scheduled_gaps(session, feed_version, rows, now)
    save_map_layers(session, map_data, now)
    stations = len(map_data["stations"]["features"])
    return f"schedule updated ({len(rows)} rows, map {stations} stations)"


def main() -> None:
    from nyc_pulse.db import make_engine, make_session_factory

    session_factory = make_session_factory(make_engine())
    with session_factory() as session:
        print(refresh_schedule(session, datetime.now(timezone.utc), force=True))


if __name__ == "__main__":
    main()
