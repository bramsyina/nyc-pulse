"""The one thing the website writes: "someone is using the map".

Arrival times are the heaviest download from MTA, so the fetcher only gets them while
someone used the map in the last 10 minutes. This note is how it knows. It's one row
with one time in it: nothing about who, where or what.
"""

import logging
import threading
from datetime import datetime, timedelta

from flask import current_app

from nyc_pulse.fetcher.buses import MAP_USED
from nyc_pulse.fetcher.polite import source
from nyc_pulse.web.context import db_session

WRITE_AT_MOST_EVERY = timedelta(seconds=60)

log = logging.getLogger("nyc_pulse.web")
_lock = threading.Lock()


def note_map_used(now: datetime) -> None:
    """Never slows a visitor down for long and never fails their request."""
    memory = current_app.extensions.setdefault("nyc_pulse_map_used", {})
    with _lock:
        last = memory.get("at")
        if last is not None and now - last < WRITE_AT_MOST_EVERY:
            return
        memory["at"] = now
    try:
        with db_session() as session:
            source(session, MAP_USED).data_time = now
            session.commit()
    except Exception as error:
        log.warning("couldn't note that the map is used: %s", type(error).__name__)
