"""The website: a Flask app that shows the LED departure board.

It only reads from the database, so a slow or broken MTA feed never makes
the page slow. Run it with:  python -m nyc_pulse.web
"""

from datetime import datetime, timezone

from flask import Flask, render_template, request

from nyc_pulse.config import NEW_YORK
from nyc_pulse.db import make_engine, make_session_factory
from nyc_pulse.web import queries

DEFAULT_STATION = "127"  # Times Sq-42 St on the 1 2 3
REFRESH_SECONDS = 30


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def create_app(database_url: str | None = None, clock=utc_now) -> Flask:
    """Build the app. Tests pass their own database URL and a fixed clock."""
    app = Flask(__name__)
    session_factory = make_session_factory(make_engine(database_url))

    @app.template_filter("ny_time")
    def ny_time(value: datetime | None, with_seconds: bool = False) -> str:
        """Show a UTC datetime as New York wall-clock time, e.g. '9:05 AM'."""
        if value is None:
            return "--:--"
        pattern = "%I:%M:%S %p" if with_seconds else "%I:%M %p"
        return value.astimezone(NEW_YORK).strftime(pattern).lstrip("0")

    @app.route("/")
    def board():
        now = clock()
        with session_factory() as session:
            stations = queries.stations_with_trains(session, now)
            station_id = request.args.get("station", DEFAULT_STATION)
            return render_template(
                "board.html",
                now=now,
                last_update=queries.last_update(session),
                lines=queries.line_statuses(session, now),
                stations=stations,
                station_id=station_id,
                station_name=queries.station_name(station_id),
                arrivals=queries.next_arrivals(session, station_id, now),
                refresh_seconds=REFRESH_SECONDS,
            )

    return app
