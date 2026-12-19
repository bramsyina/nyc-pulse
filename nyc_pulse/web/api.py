"""The JSON API. Every time is UTC (ISO 8601), every gap is in seconds.

    GET /api/lines                         every line: trains, gap vs normal, alerts
    GET /api/lines/<line>/history?hours=24 gaps over time plus the normal line
    GET /api/stations/<id>/arrivals        next trains at a station
    GET /api/alerts?line=A                 active service alerts (line is optional)
"""

from flask import Blueprint, abort, jsonify, request

from nyc_pulse import thresholds
from nyc_pulse.lines import LINES_BY_ID
from nyc_pulse.web import queries
from nyc_pulse.web.alerts import ActiveAlert, active_alerts
from nyc_pulse.web.context import db_session, iso, now
from nyc_pulse.web.security import bad_request
from nyc_pulse.web.gaps import GapStatus, gap_history
from nyc_pulse.web.waits import DirectionWait

api = Blueprint("api", __name__, url_prefix="/api")

MAX_HISTORY_HOURS = thresholds.HEADWAY_KEEP_DAYS * 24


def _seconds(value: float | None) -> int | None:
    return round(value) if value is not None else None


def gap_json(gap: GapStatus | None) -> dict:
    if gap is None:
        return {"recent_median_seconds": None, "sample_size": 0, "normal_seconds": None,
                "normal_source": None, "ratio": None, "worse_than_usual": None}
    return {
        "recent_median_seconds": _seconds(gap.recent_median),
        "sample_size": gap.sample_size,
        "normal_seconds": _seconds(gap.normal.seconds) if gap.normal else None,
        "normal_source": gap.normal.source if gap.normal else None,
        "ratio": round(gap.ratio, 2) if gap.ratio is not None else None,
        "worse_than_usual": gap.worse_than_usual,
    }


def wait_json(wait: DirectionWait) -> dict:
    return {
        "direction": wait.direction,
        "toward": wait.toward,
        "seconds_since_last_train": round(wait.wait.total_seconds()),
        "normal_gap_seconds": _seconds(wait.normal_seconds),
        "limit_seconds": round(wait.limit.total_seconds()),
        "too_long": wait.too_long,
    }


def alert_json(alert: ActiveAlert) -> dict:
    return {
        "id": alert.id,
        "type": alert.alert_type,
        "title": alert.title,
        "description": alert.description,
        "period": alert.period_text,
        "lines": alert.lines,
        "updated_at": iso(alert.updated_at),
    }


@api.get("/lines")
def lines():
    moment = now()
    with db_session() as session:
        statuses = queries.line_statuses(session, moment)
    return jsonify(
        generated_at=iso(moment),
        window_minutes=int(thresholds.RECENT_WINDOW.total_seconds() // 60),
        worse_than_usual_factor=thresholds.WORSE_THAN_USUAL_FACTOR,
        lines=[
            {
                "id": s.line.route_id,
                "label": s.line.label,
                "name": s.line.name,
                "has_data": s.has_data,
                "trains_running": s.running,
                "trips_starting_soon": s.waiting,
                "delayed_trips": s.delayed,
                "gap": gap_json(s.gap),
                "worse_than_usual": s.gap.worse_than_usual if s.gap else None,
                "no_trains_too_long": s.longest_wait is not None,
                "waits": [wait_json(w) for w in s.waits],
                "alerts": [{"id": a.id, "type": a.alert_type, "title": a.title} for a in s.alerts],
            }
            for s in statuses
        ],
    )


@api.get("/lines/<line_id>/history")
def line_history(line_id: str):
    if line_id not in LINES_BY_ID:
        abort(404)
    # Flask's type=int would quietly fall back to the default for "abc",
    # so we check the text ourselves (and its length, before turning it into a number).
    text = request.args.get("hours", "24")
    hours = int(text) if len(text) <= 3 and text.isdigit() else 0
    if not 1 <= hours <= MAX_HISTORY_HOURS:
        raise bad_request(f"hours must be a whole number from 1 to {MAX_HISTORY_HOURS}")
    moment = now()
    with db_session() as session:
        bucket, points = gap_history(session, line_id, moment, hours)
    return jsonify(
        line=line_id,
        hours=hours,
        bucket_minutes=int(bucket.total_seconds() // 60),
        normal_source=thresholds.NORMAL_SOURCE,
        points=[
            {
                "start": iso(p.start),
                "median_gap_seconds": _seconds(p.median_gap),
                "normal_gap_seconds": _seconds(p.normal_gap),
                "gaps_measured": p.gaps,
            }
            for p in points
        ],
    )


@api.get("/stations/<station_id>/arrivals")
def station_arrivals(station_id: str):
    if not queries.is_known_station(station_id):
        abort(404)
    moment = now()
    with db_session() as session:
        arrivals = queries.next_arrivals(session, station_id, moment)
    return jsonify(
        station={"id": station_id, "name": queries.station_name(station_id)},
        generated_at=iso(moment),
        arrivals=[
            {
                "line": a.line.route_id,
                "label": a.line.label,
                "headsign": a.headsign,
                "arrival_time": iso(a.arrival_time),
                "minutes": a.minutes,
                "delayed": a.delayed,
            }
            for a in arrivals
        ],
    )


@api.get("/alerts")
def alerts():
    line_id = request.args.get("line")
    if line_id is not None and line_id not in LINES_BY_ID:
        raise bad_request("line must be a line id like A, 7 or GS")
    with db_session() as session:
        found = active_alerts(session, now(), line=line_id)
    return jsonify(alerts=[alert_json(a) for a in found])

