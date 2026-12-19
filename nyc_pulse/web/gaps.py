"""Gaps now versus normal, and gap history for the charts.

"Gap" = minutes between two trains of the same line at the same platform.
"Normal" comes from the MTA timetable, or (when NORMAL_SOURCE = "history" and
we have enough weeks of data) from our own hourly summaries. See thresholds.py.
"""

import statistics
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from nyc_pulse import thresholds
from nyc_pulse.db import Headway, HourlyGap, ScheduledGap
from nyc_pulse.fetcher.history import watched_periods_by_feed, watched_throughout
from nyc_pulse.lines import LINES_BY_ID
from nyc_pulse.timeutil import floor_hour, hour_of_week


@dataclass
class Normal:
    seconds: float
    source: str  # "schedule" or "history"


@dataclass
class GapStatus:
    recent_median: float | None  # seconds, over the last RECENT_WINDOW
    sample_size: int  # how many gaps that median is based on
    normal: Normal | None
    ratio: float | None  # recent / normal
    worse_than_usual: bool | None  # None = not enough data to say


@dataclass
class HistoryPoint:
    start: datetime  # UTC start of the time bucket
    median_gap: float | None  # seconds; None when no trains were measured
    normal_gap: float | None
    gaps: int


def judge(gaps: list[float], normal: Normal | None) -> GapStatus:
    """Compare recent gaps with normal. Pure function, easy to test."""
    median = float(statistics.median(gaps)) if gaps else None
    if median is None or normal is None or len(gaps) < thresholds.MIN_GAPS_FOR_VERDICT:
        return GapStatus(median, len(gaps), normal, None, None)
    ratio = median / normal.seconds
    return GapStatus(median, len(gaps), normal, ratio, ratio >= thresholds.WORSE_THAN_USUAL_FACTOR)


def normals(session: Session, now: datetime, hours: set[int], lines: list[str] | None = None) -> dict:
    """Normal gap per (line, hour of week). Both directions are averaged, because
    "worse than usual" is judged per line."""
    query = select(ScheduledGap.line, ScheduledGap.hour_of_week, ScheduledGap.gap_seconds).where(
        ScheduledGap.hour_of_week.in_(hours)
    )
    if lines:
        query = query.where(ScheduledGap.line.in_(lines))
    by_key = defaultdict(list)
    for line, how, seconds in session.execute(query):
        by_key[(line, how)].append(seconds)
    result = {key: Normal(statistics.fmean(values), "schedule") for key, values in by_key.items()}

    if thresholds.NORMAL_SOURCE == "history":
        result.update(_history_normals(session, now, hours, lines))
    return result


def _history_normals(session: Session, now: datetime, hours: set[int], lines: list[str] | None) -> dict:
    """Our own median for each weekday and hour, if we have enough weeks of it."""
    query = select(HourlyGap.line, HourlyGap.hour_of_week, HourlyGap.hour_start, HourlyGap.median_gap_seconds).where(
        HourlyGap.hour_of_week.in_(hours),
        HourlyGap.hour_start >= now - timedelta(weeks=thresholds.HISTORY_WEEKS_USED),
        HourlyGap.hour_start < floor_hour(now) - timedelta(days=1),  # only finished past days
    )
    if lines:
        query = query.where(HourlyGap.line.in_(lines))
    per_hour = defaultdict(list)  # (line, how, hour_start) -> medians of each direction
    for line, how, hour_start, median in session.execute(query):
        per_hour[(line, how, hour_start)].append(median)
    weekly = defaultdict(list)  # (line, how) -> one value per week
    for (line, how, _hour_start), medians in per_hour.items():
        weekly[(line, how)].append(statistics.fmean(medians))
    return {
        key: Normal(float(statistics.median(values)), "history")
        for key, values in weekly.items()
        if len(values) >= thresholds.HISTORY_WEEKS_NEEDED
    }


def line_gap_statuses(session: Session, now: datetime) -> dict[str, GapStatus]:
    """Recent gaps versus normal for every line that has any data.

    We only judge a line if we watched its feed without a break for the whole
    window. Right after the fetcher starts, we could only have measured short
    gaps (a 20-minute gap needs 20 minutes of watching), so the median would
    look better than reality.
    """
    since = now - thresholds.RECENT_WINDOW
    periods = watched_periods_by_feed(session, since - thresholds.MAX_FETCH_GAP)
    watched_feeds = {
        feed for feed, feed_periods in periods.items()
        if watched_throughout(feed_periods, since, now - thresholds.SETTLE_TOLERANCE)
    }
    recent = defaultdict(list)
    for line, gap in session.execute(
        select(Headway.line, Headway.gap_seconds).where(Headway.arrived_at >= since, Headway.arrived_at <= now)
    ):
        if line in LINES_BY_ID and LINES_BY_ID[line].feed in watched_feeds:
            recent[line].append(gap)

    # Judge against the normal for the middle of the window.
    how = hour_of_week(now - thresholds.RECENT_WINDOW / 2)
    normal_by_line = {line: normal for (line, _how), normal in normals(session, now, {how}).items()}
    lines = set(recent) | set(normal_by_line)
    return {line: judge(recent.get(line, []), normal_by_line.get(line)) for line in lines}


def gap_history(session: Session, line: str, now: datetime, hours: int) -> tuple[timedelta, list[HistoryPoint]]:
    """Median gap per time bucket over the last `hours`, with the normal for each bucket."""
    bucket = timedelta(minutes=15) if hours <= 48 else timedelta(hours=1)
    start = _floor(now - timedelta(hours=hours), bucket)

    by_bucket = defaultdict(list)
    for arrived_at, gap in session.execute(
        select(Headway.arrived_at, Headway.gap_seconds).where(Headway.line == line, Headway.arrived_at >= start)
    ):
        by_bucket[_floor(arrived_at, bucket)].append(gap)

    starts = []
    moment = start
    while moment <= now:
        starts.append(moment)
        moment += bucket
    normal_by_how = {
        how: normal for (_line, how), normal in normals(session, now, {hour_of_week(s) for s in starts}, [line]).items()
    }
    points = []
    for moment in starts:
        gaps = by_bucket.get(moment, [])
        normal = normal_by_how.get(hour_of_week(moment))
        points.append(
            HistoryPoint(
                start=moment,
                median_gap=float(statistics.median(gaps)) if gaps else None,
                normal_gap=normal.seconds if normal else None,
                gaps=len(gaps),
            )
        )
    return bucket, points


def _floor(moment: datetime, bucket: timedelta) -> datetime:
    """Round a time down to its bucket, e.g. 14:37 -> 14:30 for 15-minute buckets."""
    seconds = int(bucket.total_seconds())
    epoch_seconds = int(moment.timestamp())
    return datetime.fromtimestamp(epoch_seconds - epoch_seconds % seconds, tz=moment.tzinfo)
