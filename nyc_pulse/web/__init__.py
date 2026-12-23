"""The website: a Flask app with the LED departure board, line pages and a JSON API.

It only reads from the database, so a slow or broken MTA feed never makes
the page slow. Run it with:  python -m nyc_pulse.web
"""

import mimetypes
from datetime import datetime, timezone

from flask import Flask

from nyc_pulse.config import CITY_TILES_DIR, NEW_YORK, SITE_URL
from nyc_pulse.db import make_engine, make_session_factory
from nyc_pulse.web.alerts import with_badges
from nyc_pulse.web.api import api
from nyc_pulse.web.bikes_api import bikes_api
from nyc_pulse.web.buses_api import buses_api
from nyc_pulse.web.city_api import city_api
from nyc_pulse.web.corridor_data import percent
from nyc_pulse.web.corridor_pages import corridor_pages
from nyc_pulse.web.corridors_api import corridors_api
from nyc_pulse.web.health import health
from nyc_pulse.web.map_api import map_api
from nyc_pulse.web.pages import pages
from nyc_pulse.web.pwa import pwa
from nyc_pulse.web.security import install_security
from nyc_pulse.web.events_api import events_api
from nyc_pulse.web.weather_api import weather_api


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


# The map library is a JavaScript module (.mjs). Browsers only run it when it's
# sent as JavaScript, and not every system's MIME list knows .mjs.
mimetypes.add_type("text/javascript", ".mjs")


def create_app(database_url: str | None = None, clock=utc_now) -> Flask:
    """Build the app. Tests pass their own database URL and a fixed clock."""
    app = Flask(__name__)
    app.config["SESSION_FACTORY"] = make_session_factory(make_engine(database_url))
    app.config["CLOCK"] = clock
    app.config["CITY_TILES_DIR"] = CITY_TILES_DIR
    app.jinja_env.globals["site_url"] = SITE_URL  # for link previews (_sharing.html)
    app.json.sort_keys = False  # keep API fields in the order we wrote them

    app.register_blueprint(pages)
    app.register_blueprint(corridor_pages)
    app.register_blueprint(api)
    app.register_blueprint(map_api)
    app.register_blueprint(bikes_api)
    app.register_blueprint(buses_api)
    app.register_blueprint(corridors_api)
    app.register_blueprint(weather_api)
    app.register_blueprint(events_api)
    app.register_blueprint(city_api)
    app.register_blueprint(health)
    app.register_blueprint(pwa)
    install_security(app)

    @app.template_filter("ny_time")
    def ny_time(value: datetime | None, with_seconds: bool = False) -> str:
        """Show a UTC datetime as New York wall-clock time, e.g. '9:05 AM'."""
        if value is None:
            return "--:--"
        pattern = "%I:%M:%S %p" if with_seconds else "%I:%M %p"
        return value.astimezone(NEW_YORK).strftime(pattern).lstrip("0")

    @app.template_filter("minutes")
    def minutes(seconds: float | None) -> str:
        """Seconds -> "7 min" for the board."""
        if seconds is None:
            return "--"
        return f"{round(seconds / 60)} min"

    app.add_template_filter(percent, "percent")
    app.add_template_filter(with_badges, "with_badges")
    return app
