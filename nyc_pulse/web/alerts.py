"""Reading MTA service alerts that are active right now."""

import re
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from markupsafe import Markup, escape
from sqlalchemy import select
from sqlalchemy.orm import Session

from nyc_pulse.db import ServiceAlert, ServiceAlertLine, ServiceAlertPeriod, latest_ok_runs
from nyc_pulse.fetcher.service_alerts import FEED_ID
from nyc_pulse.lines import LINES

# The alerts feed is fetched every 2 minutes; older than this means it's down.
ALERTS_STALE_AFTER = timedelta(minutes=10)


@dataclass
class ActiveAlert:
    id: str
    alert_type: str
    title: str
    description: str | None
    period_text: str | None
    updated_at: datetime | None
    lines: list[str] = field(default_factory=list)


def importance(alert_type: str) -> int:
    """Lower = more important, for sorting. Disruptions first, notices last."""
    text = alert_type.lower()
    for rank, word in enumerate(["suspend", "delay", "reduced", "no scheduled", "reroute", "planned"]):
        if word in text:
            return rank
    return 9


def is_active(periods: list[tuple[datetime | None, datetime | None]], now: datetime) -> bool:
    """Active when now falls in any period. An alert without periods is always active."""
    if not periods:
        return True
    return any((start is None or start <= now) and (end is None or now < end) for start, end in periods)


def active_alerts(session: Session, now: datetime, line: str | None = None) -> list[ActiveAlert]:
    run = latest_ok_runs(session).get(FEED_ID)
    if run is None or now - run.fetched_at > ALERTS_STALE_AFTER:
        return []

    alerts = {a.id: a for a in session.scalars(select(ServiceAlert).where(ServiceAlert.last_seen_run_id == run.id))}
    if not alerts:
        return []
    periods = defaultdict(list)
    for alert_id, start, end in session.execute(
        select(ServiceAlertPeriod.alert_id, ServiceAlertPeriod.starts_at, ServiceAlertPeriod.ends_at).where(
            ServiceAlertPeriod.alert_id.in_(alerts)
        )
    ):
        periods[alert_id].append((start, end))
    lines = defaultdict(list)
    for alert_id, line_id in session.execute(
        select(ServiceAlertLine.alert_id, ServiceAlertLine.line).where(ServiceAlertLine.alert_id.in_(alerts))
    ):
        lines[alert_id].append(line_id)

    order = {l.route_id: i for i, l in enumerate(LINES)}
    result = [
        ActiveAlert(
            id=alert.id,
            alert_type=alert.alert_type,
            title=alert.title,
            description=alert.description,
            period_text=alert.period_text,
            updated_at=alert.updated_at,
            lines=sorted(lines[alert.id], key=lambda l: order.get(l, 99)),
        )
        for alert in alerts.values()
        if is_active(periods[alert.id], now) and (line is None or line in lines[alert.id])
    ]
    newest_first = sorted(result, key=lambda a: a.updated_at.timestamp() if a.updated_at else 0, reverse=True)
    return sorted(newest_first, key=lambda a: importance(a.alert_type))  # stable sort keeps newest first


# The MTA writes line bullets in alert text as "[A]" or "[6]". We swap those
# for our own badges; other bracketed words like "[shuttle bus icon]" become
# plain words.
_BRACKETED = re.compile(r"\[([^\]]{1,40})\]")
_LINE_BY_LABEL = {}
for _line in LINES:
    _LINE_BY_LABEL.setdefault(_line.label, _line)
    _LINE_BY_LABEL.setdefault(_line.route_id, _line)


def with_badges(text: str | None) -> Markup:
    """Escape alert text for HTML and draw our badges for "[A]"-style bullets."""
    if not text:
        return Markup("")

    def replace(match: re.Match) -> str:
        inner = match.group(1).strip()
        line = _LINE_BY_LABEL.get(inner)
        if line is None:
            return inner.removesuffix(" icon")  # already escaped below
        return (
            f'<span class="badge badge-inline" style="background: {line.color}; color: {line.text_color}">'
            f"{escape(line.label)}</span>"
        )

    escaped = str(escape(text))  # brackets survive escaping, other HTML doesn't
    return Markup(_BRACKETED.sub(replace, escaped).replace("\n", "<br>"))
