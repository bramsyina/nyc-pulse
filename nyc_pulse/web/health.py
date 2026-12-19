"""GET /health for uptime monitoring (for example UptimeRobot or Better Stack).

200 when the database answers and the fetcher stored a feed recently,
503 otherwise. On purpose it says no more than that: no error messages,
versions or addresses, which would only help an attacker.
"""

import logging

from flask import Blueprint, jsonify
from sqlalchemy import func, select

from nyc_pulse import thresholds
from nyc_pulse.db import FetchRun
from nyc_pulse.web.context import db_session, now

health = Blueprint("health", __name__)
log = logging.getLogger("nyc_pulse.web")


@health.get("/health")
def health_check():
    moment = now()
    try:
        with db_session() as session:
            last_fetch = session.scalar(select(func.max(FetchRun.fetched_at)).where(FetchRun.ok))
    except Exception:
        log.exception("health check: database unreachable")
        return _answer({"status": "error", "database": "unreachable", "last_fetch_seconds_ago": None}, 503)

    age = round((moment - last_fetch).total_seconds()) if last_fetch else None
    fresh = age is not None and age <= thresholds.HEALTH_MAX_FETCH_AGE.total_seconds()
    body = {"status": "ok" if fresh else "stale", "database": "ok", "last_fetch_seconds_ago": age}
    return _answer(body, 200 if fresh else 503)


def _answer(body: dict, code: int):
    response = jsonify(body)
    response.status_code = code
    response.headers["Cache-Control"] = "no-store"  # always a fresh answer, never a cached one
    return response
