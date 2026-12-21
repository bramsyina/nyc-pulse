"""The HTML pages: the map (home page), the departure board and one page per line."""

from flask import Blueprint, Response, abort, redirect, render_template, request, url_for

from nyc_pulse import thresholds
from nyc_pulse.lines import LINES, LINES_BY_ID
from nyc_pulse.web import queries
from nyc_pulse.web.alerts import active_alerts
from nyc_pulse.web.chart import build_chart
from nyc_pulse.web.context import db_session, now
from nyc_pulse.web.gaps import gap_history
from nyc_pulse.web.security import use_map_policy

pages = Blueprint("pages", __name__)

DEFAULT_STATION = "127"  # Times Sq-42 St on the 1 2 3
REFRESH_SECONDS = 30
BOARD_ALERTS = 5  # how many service alerts fit on the board
CHART_HOURS = 24


@pages.get("/")
def map_page():
    """The 3D map. Its data comes from /api/map/* (see map_api.py), loaded by static/map/app.js."""
    if "station" in request.args:
        # Before the map, the board lived here: keep old links to a station working.
        station_id = request.args["station"]
        return redirect(url_for("pages.board", station=station_id if queries.is_known_station(station_id) else None))
    use_map_policy()
    return render_template("map.html", default_station=DEFAULT_STATION)


@pages.get("/about")
def about():
    """Where the data comes from, and the credits."""
    return render_template("about.html")


@pages.get("/board")
def board():
    moment = now()
    station_id = request.args.get("station", DEFAULT_STATION)
    if not queries.is_known_station(station_id):
        station_id = DEFAULT_STATION  # a typo or a made-up id: just show the default
    with db_session() as session:
        alerts = active_alerts(session, moment)
        return render_template(
            "board.html",
            now=moment,
            last_update=queries.last_update(session),
            lines=queries.line_statuses(session, moment),
            stations=queries.stations_with_trains(session, moment),
            station_id=station_id,
            station_name=queries.station_name(station_id),
            arrivals=queries.next_arrivals(session, station_id, moment),
            alerts=alerts[:BOARD_ALERTS],
            more_alerts=max(0, len(alerts) - BOARD_ALERTS),
            refresh_seconds=REFRESH_SECONDS,
        )


@pages.get("/line-colors.css")
def line_colors():
    """Our badge colors as CSS classes (.line-A and so on), made from lines.py so
    the colors live in one place."""
    css = "\n".join(
        f".line-{line.route_id} {{ background: {line.color}; color: {line.text_color}; }}" for line in LINES
    )
    response = Response(css + "\n", mimetype="text/css")
    response.cache_control.public = True
    response.cache_control.max_age = 3600
    return response


@pages.get("/lines/<line_id>")
def line_page(line_id: str):
    line = LINES_BY_ID.get(line_id)
    if line is None:
        abort(404)
    moment = now()
    with db_session() as session:
        status = next(s for s in queries.line_statuses(session, moment) if s.line.route_id == line_id)
        bucket, points = gap_history(session, line_id, moment, CHART_HOURS)
        return render_template(
            "line.html",
            now=moment,
            last_update=queries.last_update(session),
            status=status,
            line=line,
            chart=build_chart(points, bucket),
            chart_hours=CHART_HOURS,
            window_minutes=int(thresholds.RECENT_WINDOW.total_seconds() // 60),
            factor=thresholds.WORSE_THAN_USUAL_FACTOR,
            no_train_factor=thresholds.NO_TRAIN_FACTOR,
            no_train_min=int(thresholds.NO_TRAIN_MIN_WAIT.total_seconds() // 60),
            refresh_seconds=REFRESH_SECONDS * 2,
        )
