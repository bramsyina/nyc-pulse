"""The MTA's subway service alerts: planned work, suspensions, delays.

We read the JSON version of the GTFS-realtime alerts feed. It holds the same
data as the binary version, plus the MTA's own extra fields (the alert type
such as "Delays", and a readable period such as "Sat 7 AM to 7 PM"), which
the binary version hides in an extension our library can't decode.

Each fetch stores every alert in the feed. "Active" is decided when reading:
the alert must be in the newest fetch, and now must fall inside one of its
active periods. Planned work for next weekend is stored but not shown yet.
"""

from dataclasses import dataclass, field
from datetime import datetime, timezone

import requests
from sqlalchemy import delete, insert
from sqlalchemy.orm import Session

from nyc_pulse.config import USER_AGENT
from nyc_pulse.db import FetchRun, ServiceAlert, ServiceAlertLine, ServiceAlertPeriod
from nyc_pulse.fetcher.store import upsert
from nyc_pulse.lines import line_for_route

FEED_ID = "subway-alerts"
URL = "https://api-endpoint.mta.info/Dataservice/mtagtfsfeeds/camsys%2Fsubway-alerts.json"
REQUEST_TIMEOUT_SECONDS = 20
MERCURY = "transit_realtime.mercury_alert"  # the MTA's extension fields


@dataclass
class ParsedServiceAlert:
    id: str
    alert_type: str
    title: str
    description: str | None
    period_text: str | None
    updated_at: datetime | None
    lines: list[str] = field(default_factory=list)
    periods: list[tuple[datetime | None, datetime | None]] = field(default_factory=list)


def _utc(seconds) -> datetime | None:
    return datetime.fromtimestamp(int(seconds), tz=timezone.utc) if seconds else None


def english_text(translated: dict | None) -> str | None:
    """Pick the plain English text (not the "en-html" version)."""
    for translation in (translated or {}).get("translation", []):
        if translation.get("language") in ("en", None) and translation.get("text"):
            return translation["text"].strip()
    return None


def parse_service_alerts(data: dict) -> tuple[datetime | None, list[ParsedServiceAlert]]:
    """Turn the decoded JSON feed into a list of alerts."""
    alerts = []
    for entity in data.get("entity", []):
        alert = entity.get("alert")
        if not alert:
            continue
        extra = alert.get(MERCURY, {})
        routes = {informed.get("route_id") for informed in alert.get("informed_entity", [])}
        alerts.append(
            ParsedServiceAlert(
                id=entity["id"],
                alert_type=extra.get("alert_type") or "Alert",
                title=english_text(alert.get("header_text")) or "Service alert",
                description=english_text(alert.get("description_text")),
                period_text=english_text(extra.get("human_readable_active_period")),
                updated_at=_utc(extra.get("updated_at")),
                lines=sorted({line_for_route(route) for route in routes if route}),
                periods=[(_utc(p.get("start")), _utc(p.get("end"))) for p in alert.get("active_period", [])],
            )
        )
    return _utc(data.get("header", {}).get("timestamp")), alerts


def save_service_alerts(session: Session, alerts: list[ParsedServiceAlert], fetched_at: datetime, feed_timestamp=None):
    """Store one fetch of the alerts feed and return its FetchRun row."""
    run = FetchRun(feed_id=FEED_ID, fetched_at=fetched_at, feed_timestamp=feed_timestamp, ok=True, trip_count=len(alerts))
    session.add(run)
    session.flush()

    rows = [
        {
            "id": a.id,
            "alert_type": a.alert_type[:80],
            "title": a.title,
            "description": a.description,
            "period_text": a.period_text,
            "updated_at": a.updated_at,
            "first_seen_at": fetched_at,
            "last_seen_at": fetched_at,
            "last_seen_run_id": run.id,
        }
        for a in {a.id: a for a in alerts}.values()
    ]
    upsert(session, ServiceAlert, rows, key=["id"])

    # Lines and periods can change when the MTA edits an alert, so we simply
    # replace them for every alert in this fetch.
    ids = [row["id"] for row in rows]
    if ids:
        session.execute(delete(ServiceAlertLine).where(ServiceAlertLine.alert_id.in_(ids)))
        session.execute(delete(ServiceAlertPeriod).where(ServiceAlertPeriod.alert_id.in_(ids)))
    line_rows = [{"alert_id": a.id, "line": line} for a in alerts for line in a.lines]
    period_rows = [{"alert_id": a.id, "starts_at": start, "ends_at": end} for a in alerts for start, end in a.periods]
    if line_rows:
        session.execute(insert(ServiceAlertLine), list({(r["alert_id"], r["line"]): r for r in line_rows}.values()))
    if period_rows:
        session.execute(insert(ServiceAlertPeriod), period_rows)
    session.commit()
    return run


def fetch_service_alerts(session: Session, now: datetime) -> str:
    """Download, parse and store the alerts feed. Returns a short status."""
    response = requests.get(URL, timeout=REQUEST_TIMEOUT_SECONDS, headers={"User-Agent": USER_AGENT})
    response.raise_for_status()
    feed_timestamp, alerts = parse_service_alerts(response.json())
    save_service_alerts(session, alerts, now, feed_timestamp)
    return f"{len(alerts)} service alerts"
