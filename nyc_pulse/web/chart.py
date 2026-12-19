"""Build the "today vs normal" chart: SVG lines plus HTML axis labels.

The lines live in an SVG that stretches to any width (preserveAspectRatio
"none", with strokes that keep their thickness). The axis labels are ordinary
HTML placed by percentage, so the text stays readable on a phone instead of
shrinking with the drawing.
"""

import math
from dataclasses import dataclass, field
from datetime import timedelta

from nyc_pulse.config import NEW_YORK
from nyc_pulse.web.gaps import HistoryPoint

WIDTH, HEIGHT = 1000, 100  # the SVG's own coordinate system


@dataclass
class Label:
    text: str
    percent: float  # 0-100 along the axis
    minor: bool = False  # hidden on narrow screens


@dataclass
class Chart:
    today_paths: list[str]
    normal_path: str
    gridlines: list[float]  # y in SVG units
    y_labels: list[Label]
    x_labels: list[Label]
    points: list[dict] = field(default_factory=list)  # for the hover tooltip and table
    has_data: bool = False


def nice_step(top_minutes: float) -> int:
    """Gridline spacing in minutes that gives about 4 lines."""
    for step in (1, 2, 5, 10, 15, 20, 30, 60):
        if top_minutes / step <= 5:
            return step
    return 60


def build_chart(points: list[HistoryPoint], bucket: timedelta) -> Chart:
    values = [p.median_gap for p in points if p.median_gap] + [p.normal_gap for p in points if p.normal_gap]
    top_minutes = max(values) / 60 if values else 10
    step = nice_step(top_minutes * 1.1)
    y_max = step * math.ceil(top_minutes * 1.1 / step)  # minutes at the top edge

    count = max(len(points), 1)

    def x(index: int) -> float:
        return (index + 0.5) / count * WIDTH  # middle of the bucket

    def y(seconds: float) -> float:
        return HEIGHT - (seconds / 60) / y_max * HEIGHT

    # Today: break the line where no trains were measured, instead of
    # drawing a straight line across the hole.
    today_paths, current = [], []
    for i, point in enumerate(points):
        if point.median_gap is None:
            if current:
                today_paths.append(current)
            current = []
        else:
            current.append((x(i), y(point.median_gap)))
    if current:
        today_paths.append(current)
    half_bucket = WIDTH / count / 2
    today_svg = [_path(seg if len(seg) > 1 else [(seg[0][0] - half_bucket, seg[0][1]), (seg[0][0] + half_bucket, seg[0][1])]) for seg in today_paths]

    normal_points = [(x(i), y(p.normal_gap)) for i, p in enumerate(points) if p.normal_gap is not None]

    y_labels = [Label(f"{m} min", 100 - m / y_max * 100) for m in range(0, y_max + 1, step)]
    gridlines = [HEIGHT - m / y_max * HEIGHT for m in range(step, y_max + 1, step)]

    x_labels = []
    for i, point in enumerate(points):
        local = point.start.astimezone(NEW_YORK)
        if local.minute == 0 and local.hour % 3 == 0:
            text = local.strftime("%I %p").lstrip("0")
            x_labels.append(Label(text, x(i) / WIDTH * 100, minor=local.hour % 6 != 0))

    return Chart(
        today_paths=today_svg,
        normal_path=_path(normal_points),
        gridlines=gridlines,
        y_labels=y_labels,
        x_labels=x_labels,
        points=[
            {
                "x": round(x(i) / WIDTH * 100, 2),
                "time": _time_range(p, bucket),
                "today": round(p.median_gap / 60, 1) if p.median_gap else None,
                "normal": round(p.normal_gap / 60, 1) if p.normal_gap else None,
            }
            for i, p in enumerate(points)
        ],
        has_data=any(p.median_gap for p in points),
    )


def _path(points: list[tuple[float, float]]) -> str:
    if not points:
        return ""
    return "M" + " L".join(f"{px:.1f},{py:.1f}" for px, py in points)


def _time_range(point: HistoryPoint, bucket: timedelta) -> str:
    start = point.start.astimezone(NEW_YORK)
    end = (point.start + bucket).astimezone(NEW_YORK)
    return f"{start.strftime('%I:%M').lstrip('0')}-{end.strftime('%I:%M %p').lstrip('0')}"
