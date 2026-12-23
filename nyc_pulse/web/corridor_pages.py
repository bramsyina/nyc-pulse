"""The pages about the 50 priority bus corridors: the list, one page each, how we measure, and a CSV."""

import csv
import io
import math

from flask import Blueprint, Response, abort, render_template, request

from nyc_pulse.buses import speeds
from nyc_pulse.buses.corridors import GOAL_PERCENT, PLAN, all_corridors, official_speeds
from nyc_pulse.web import corridor_data
from nyc_pulse.web.chart import HEIGHT, WIDTH, Label
from nyc_pulse.web.context import db_session, now
from nyc_pulse.web.corridor_data import View, percent

corridor_pages = Blueprint("corridor_pages", __name__)

LAST = float("inf")  # corridors without a number go to the end of the list
SORTS = {
    "number": ("Number", lambda v: v.id),
    "name": ("Name", lambda v: v.name),
    "borough": ("Borough", lambda v: (v.boroughs, v.id)),
    "up": ("Biggest rise", lambda v: LAST if v.change is None else -v.change),
    "down": ("Biggest drop", lambda v: LAST if v.change is None else v.change),
    "slow": ("Slowest", lambda v: LAST if v.now is None else v.now),
    "data": ("Most data", lambda v: -(v.trips_before + v.trips_now) if v.change is not None else LAST),
}
SCALE_MPH = (3, 14)  # the small charts in the list all run from and to these speeds
VERDICTS = ["faster", "slower", "no clear change", corridor_data.TOO_EARLY, corridor_data.NO_DATA]


def counts(views: list[View]) -> dict[str, int]:
    return {verdict: sum(v.verdict == verdict for v in views) for verdict in VERDICTS}


def rule_test() -> dict:
    """What our own rule says about four months before the plan: how often does "faster" or
    "slower" come up when there was no plan yet?"""
    results = [c["test"] for c in official_speeds()["corridors"].values() if c["test"]]
    return {"tested": len(results), **{word: sum(r["direction"] == word for r in results) for word in ("faster", "slower")}}


def common(session, moment) -> dict:
    return {"now": moment, "plan": PLAN, "goal": GOAL_PERCENT, "newest": corridor_data.newest_month(session), "source_page": speeds.SOURCE_PAGE}


@corridor_pages.get("/corridors")
def corridor_list():
    sort = request.args.get("sort", "number")
    if sort not in SORTS:
        sort = "number"
    moment = now()
    with db_session() as session:
        views = sorted(corridor_data.all_views(session, moment), key=SORTS[sort][1])
        return render_template("corridors.html", views=views, sorts={key: name for key, (name, _) in SORTS.items()}, sort=sort,
                               counts=counts(views), scale=SCALE_MPH, **common(session, moment))


@corridor_pages.get("/corridors/<int:number>")
def corridor_page(number: int):
    moment = now()
    with db_session() as session:
        found = corridor_data.one_view(session, number, moment)
        if found is None:
            abort(404)
        others = corridor_data.elsewhere(found.codes)
        return render_template("corridor.html", c=found, chart=month_chart(corridor_data.months(session, number), found.goal),
                               others=others, months_text="August to November", **common(session, moment))


@corridor_pages.get("/corridors/method")
def method():
    moment = now()
    with db_session() as session:
        return render_template("method.html", counts=counts(corridor_data.all_views(session, moment)), test=rule_test(), speeds=speeds,
                               approximate=sum(c["ends"] == "map" for c in all_corridors()), **common(session, moment))


@corridor_pages.get("/corridors.csv")
def corridor_csv():
    """Our own summaries. The state's data may be used freely; it's credited in every row."""
    out = io.StringIO()
    write = csv.writer(out, lineterminator="\n")
    write.writerow(["corridor", "name", "boroughs", "from", "to", "ends", "project", "announced_finished", "what_was_finished", "result", "mph_before", "mph_now", "change_percent",
                    "goal_mph", "change_percent_other_streets", "change_percent_before_the_plan", "bus_trips_before", "bus_trips_now",
                    "share_of_corridor_measured", "before", "now", "source"])
    with db_session() as session:
        views = corridor_data.all_views(session, now())

    def number(value, digits=2):
        return "" if value is None else f"{value:.{digits}f}"

    for v in views:
        write.writerow([v.id, v.name, v.boroughs, v.start, v.end, v.ends_text, v.status, v.finished["date"] if v.finished else "not known",
                        v.finished["what"] if v.finished else "", v.verdict,
                        number(v.before), number(v.now), number(v.change, 1), number(v.goal), number(v.context, 1), number(v.earlier, 1),
                        v.trips_before, v.trips_now, number(v.covered), "Aug-Nov 2025, weekdays 7 AM-7 PM", "Aug-Nov 2026, weekdays 7 AM-7 PM",
                        "NYC Pulse, calculated from MTA bus speeds on data.ny.gov (kufs-yh3x)"])
    return Response(out.getvalue(), mimetype="text/csv", headers={
        "Content-Disposition": 'attachment; filename="nyc-pulse-bus-corridors.csv"',
        "Cache-Control": "public, max-age=3600"})  # Cloudflare keeps .csv files anyway: this says for how long


# --- the month by month chart ---------------------------------------------------------


def month_chart(months: list[corridor_data.Month], goal: float | None) -> dict | None:
    """Two lines, the same month in two years, and the goal as a level line."""
    if not months or goal is None:
        return None
    values = [m.before for m in months] + [m.now for m in months] + [goal]
    top, bottom = math.ceil(max(values) + 0.3), max(0, math.floor(min(values) - 0.3))
    step = 1 if top - bottom <= 6 else 2

    def x(i):
        return (i + 0.5) / len(months) * WIDTH

    def y(value):
        return HEIGHT - (value - bottom) / (top - bottom) * HEIGHT

    def line(field):
        return "M" + " L".join(f"{x(i):.1f},{y(getattr(m, field)):.1f}" for i, m in enumerate(months))

    ticks = list(range(bottom, top + 1, step))
    compared = [i for i, m in enumerate(months) if m.compared]
    return {
        "before": line("before"), "now": line("now"), "goal": round(y(goal), 1), "goal_percent": round(y(goal) / HEIGHT * 100, 1),
        "band": (x(compared[0]) - WIDTH / len(months) / 2, WIDTH / len(months) * len(compared)) if compared else None,
        "gridlines": [y(t) for t in ticks[1:]], "y_labels": [Label(f"{t} mph", y(t) / HEIGHT * 100) for t in ticks],
        "x_labels": [Label(m.label, x(i) / WIDTH * 100, minor=i % 2 == 1) for i, m in enumerate(months)],
        "bottom": bottom, "months": months,
        "points": [{"x": round(x(i) / WIDTH * 100, 2), "time": f"{m.name}, weekdays", "rows": [
            [f"{m.now:.1f} mph", str(m.year), "key-today"], [f"{m.before:.1f} mph", str(m.year - 1), "key-normal"],
            [percent((m.now / m.before - 1) * 100), "change", ""]]} for i, m in enumerate(months)],
    }
