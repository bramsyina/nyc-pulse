"""Citi Bike: every station's bikes, e-bikes and free docks.

Citi Bike publishes its system in GBFS ("General Bikeshare Feed Specification")
version 2.3. A small discovery file lists the real feeds; we use two of them:

    station_information   where each station is and how many docks it has
                          (rarely changes: we check hourly, download only if changed)
    station_status        what each station has now; we read it every minute,
                          but never sooner than the feed's own "ttl" allows

Each status read:
- overwrites bike_status (one row per station: "now"),
- adds a bike_snapshots row for each station whose numbers changed,
- adds one minute to that station's bike_hourly summary for this hour.

Data: Citi Bike / Lyft, used under the Citi Bike Data Sharing Policy
(https://citibikenyc.com/data-sharing-policy). It's our map's backend only:
never re-published as a dataset (see web/bikes_api.py).
"""

import json
from datetime import datetime, timedelta, timezone

from sqlalchemy import case, delete, select
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.orm import Session

from nyc_pulse import thresholds
from nyc_pulse.areas import area_of
from nyc_pulse.db import BikeHourly, BikeSnapshot, BikeStation, BikeStatus
from nyc_pulse.fetcher.polite import get_if_changed, source
from nyc_pulse.fetcher.store import upsert
from nyc_pulse.timeutil import floor_hour, hour_of_week

DISCOVERY_URL = "https://gbfs.citibikenyc.com/gbfs/2.3/gbfs.json"
DEFAULT_TTL_SECONDS = 60


def _utc(seconds) -> datetime | None:
    return datetime.fromtimestamp(int(seconds), tz=timezone.utc) if seconds else None


def region_name(region: str | None) -> str:
    """GBFS region names ("JC District") -> what we show."""
    region = (region or "").lower()
    if "jc" in region or "jersey" in region:
        return "Jersey City"
    if "hoboken" in region:
        return "Hoboken"
    return "New York"


# --- parsing (pure functions, tested with saved sample feeds) ---------------------------


def parse_feed_urls(discovery: dict) -> dict[str, str]:
    """{"station_status": url, ...} from the discovery file (English feeds)."""
    languages = discovery.get("data", {})
    feeds = (languages.get("en") or next(iter(languages.values()), {})).get("feeds", [])
    return {feed["name"]: feed["url"] for feed in feeds}


def parse_station_information(data: dict, regions: dict | None = None) -> list[dict]:
    """Rows for bike_stations. Stations without a place or docks are skipped."""
    region_names = {r["region_id"]: r["name"] for r in (regions or {}).get("data", {}).get("regions", [])}
    rows = []
    for station in data.get("data", {}).get("stations", []):
        try:
            lat, lon = float(station["lat"]), float(station["lon"])
            capacity = int(station.get("capacity") or 0)
        except (KeyError, TypeError, ValueError):
            continue
        if not station.get("station_id") or capacity <= 0:
            continue
        rows.append({
            "station_id": str(station["station_id"])[:64],
            "name": str(station.get("name") or "Citi Bike station")[:200],
            "lat": lat,
            "lon": lon,
            "capacity": capacity,
            "region": region_name(region_names.get(station.get("region_id"))),
            "area": area_of(lat, lon),
        })
    return rows


def parse_station_status(data: dict) -> tuple[datetime | None, int, list[dict]]:
    """(when the feed was built, its ttl in seconds, one row per station)."""
    rows = []
    for station in data.get("data", {}).get("stations", []):
        if not station.get("station_id"):
            continue
        bikes = max(0, int(station.get("num_bikes_available") or 0))  # e-bikes included
        rows.append({
            "station_id": str(station["station_id"])[:64],
            "bikes": bikes,
            "ebikes": min(bikes, max(0, int(station.get("num_ebikes_available") or 0))),
            "docks": max(0, int(station.get("num_docks_available") or 0)),
            # Closed for rentals or returns is "out of service", never "empty" or "full".
            "in_service": bool(station.get("is_installed") and station.get("is_renting") and station.get("is_returning")),
            "reported_at": _utc(station.get("last_reported")),
        })
    ttl = int(data.get("ttl") or DEFAULT_TTL_SECONDS)
    return _utc(data.get("last_updated")), ttl, rows


def station_state(bikes: int, docks: int, in_service: bool) -> str:
    """What a rider needs to know at a glance."""
    if not in_service:
        return "closed"
    if bikes == 0:
        return "empty"
    if docks == 0:
        return "full"
    if bikes <= thresholds.BIKE_FEW:
        return "few"
    return "ok"


# --- storing ------------------------------------------------------------------------------


def _feed_urls(session: Session, now: datetime, download=get_if_changed) -> dict[str, str]:
    """The feed addresses from the discovery file, looked up again hourly."""
    state = source(session, "bike_feeds")
    if state.body is None or state.fetched_at is None or now - state.fetched_at > timedelta(hours=1):
        found = download(DISCOVERY_URL, state, now)
        if found.changed:
            state.body = json.dumps(parse_feed_urls(json.loads(found.content)))
    return json.loads(state.body or "{}")


def refresh_stations(session: Session, now: datetime, download=get_if_changed) -> str | None:
    """Hourly: station places and docks, downloaded only if they changed."""
    urls = _feed_urls(session, now, download)
    state = source(session, "bike_info")
    info = download(urls["station_information"], state, now)
    if not info.changed:
        session.commit()
        return None
    regions = {}
    if "system_regions" in urls:
        regions_state = source(session, "bike_regions")
        regions_download = download(urls["system_regions"], regions_state, now)
        if regions_download.changed:
            regions_state.body = regions_download.content.decode("utf-8")
        regions = json.loads(regions_state.body or "{}")
    rows = parse_station_information(json.loads(info.content), regions)
    for row in rows:
        row["updated_at"] = now
    upsert(session, BikeStation, rows, key=["station_id"])
    gone = {s for s in session.scalars(select(BikeStation.station_id))} - {r["station_id"] for r in rows}
    if gone and rows:  # stations Citi Bike removed
        session.execute(delete(BikeStation).where(BikeStation.station_id.in_(gone)))
        session.execute(delete(BikeStatus).where(BikeStatus.station_id.in_(gone)))
    state.data_time = now
    session.commit()
    return f"bike stations {len(rows)}"


def save_status(session: Session, rows: list[dict], now: datetime) -> dict:
    """Store one station_status read. Returns counts for the log line."""
    known = set(session.scalars(select(BikeStation.station_id)))
    rows = [row for row in rows if row["station_id"] in known]
    current = {s.station_id: s for s in session.scalars(select(BikeStatus))}

    snapshots = []
    for row in rows:
        old = current.get(row["station_id"])
        numbers = (row["bikes"], row["ebikes"], row["docks"], row["in_service"])
        if old is None or (old.bikes, old.ebikes, old.docks, old.in_service) != numbers:
            snapshots.append({"station_id": row["station_id"], "at": now, "bikes": row["bikes"],
                              "ebikes": row["ebikes"], "docks": row["docks"], "in_service": row["in_service"]})
    if snapshots:
        session.execute(BikeSnapshot.__table__.insert(), snapshots)

    upsert(session, BikeStatus, [{**row, "reported_at": row["reported_at"] or now, "fetched_at": now} for row in rows],
           key=["station_id"])
    gone = set(current) - {row["station_id"] for row in rows}
    if gone and rows:
        session.execute(delete(BikeStatus).where(BikeStatus.station_id.in_(gone)))

    _add_to_hourly(session, [row for row in rows if row["in_service"]], now)
    return {
        "stations": len(rows),
        "in_service": sum(row["in_service"] for row in rows),
        "empty": sum(1 for row in rows if station_state(row["bikes"], row["docks"], row["in_service"]) == "empty"),
        "changed": len(snapshots),
    }


def _add_to_hourly(session: Session, rows: list[dict], now: datetime) -> None:
    """Add this minute to each station's summary for the current hour."""
    if not rows:
        return
    hour = floor_hour(now)
    summary = [{
        "station_id": row["station_id"],
        "hour_start": hour,
        "hour_of_week": hour_of_week(hour),
        "samples": 1,
        "bikes_sum": row["bikes"],
        "min_bikes": row["bikes"],
        "empty_samples": int(row["bikes"] == 0),
        "full_samples": int(row["docks"] == 0),
    } for row in rows]
    dialect = session.get_bind().dialect.name
    insert = {"sqlite": sqlite.insert, "postgresql": postgresql.insert}[dialect](BikeHourly)
    table, new = BikeHourly.__table__.c, insert.excluded
    statement = insert.on_conflict_do_update(
        index_elements=["station_id", "hour_start"],
        set_={
            "samples": table.samples + new.samples,
            "bikes_sum": table.bikes_sum + new.bikes_sum,
            "min_bikes": case((new.min_bikes < table.min_bikes, new.min_bikes), else_=table.min_bikes),
            "empty_samples": table.empty_samples + new.empty_samples,
            "full_samples": table.full_samples + new.full_samples,
        },
    )
    session.execute(statement, summary)


def fetch_bike_status(session: Session, now: datetime, download=get_if_changed) -> str | None:
    """Every cycle: read station_status, unless its ttl says it can't have changed yet."""
    state = source(session, "bike_status")
    ttl = int(json.loads(state.body or "{}").get("ttl", DEFAULT_TTL_SECONDS))
    if state.data_time and now < state.data_time + timedelta(seconds=ttl):
        return None  # the feed promised nothing new before then: don't ask
    if session.scalar(select(BikeStation.station_id).limit(1)) is None:
        refresh_stations(session, now, download)
    urls = _feed_urls(session, now, download)
    status = download(urls["station_status"], state, now)
    if not status.changed:
        session.commit()
        return None
    feed_time, ttl, rows = parse_station_status(json.loads(status.content))
    counts = save_status(session, rows, now)
    state.data_time = feed_time or now
    state.body = json.dumps({"ttl": ttl})
    session.commit()
    return f"bikes {counts['in_service']}/{counts['stations']} in service, {counts['empty']} empty"


def delete_old_bike_data(session: Session, now: datetime) -> int:
    """Snapshots older than 7 days, hourly summaries older than 6 weeks."""
    deleted = 0
    for statement in (
        delete(BikeSnapshot).where(BikeSnapshot.at < now - timedelta(days=thresholds.BIKE_SNAPSHOT_KEEP_DAYS)),
        delete(BikeHourly).where(BikeHourly.hour_start < now - timedelta(days=thresholds.BIKE_HOURLY_KEEP_DAYS)),
    ):
        deleted += session.execute(statement).rowcount or 0
    session.commit()
    return deleted
