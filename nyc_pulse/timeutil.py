"""Small time helpers. Everything is stored in UTC; "hour of the week" is New York time."""

from datetime import datetime, timedelta

from nyc_pulse.config import NEW_YORK

HOURS_PER_WEEK = 7 * 24


def hour_of_week(moment: datetime) -> int:
    """0 = Monday 0:00-0:59 in New York, 167 = Sunday 23:00-23:59.

    The MTA timetable runs on New York time, so a Monday 8 AM rush hour is
    always hour 8, whether it's summer or winter time.
    """
    local = moment.astimezone(NEW_YORK)
    return local.weekday() * 24 + local.hour


def floor_hour(moment: datetime) -> datetime:
    """Cut a UTC time down to the start of its hour, e.g. 14:37 -> 14:00.

    New York is a whole number of hours away from UTC, so UTC hours and New
    York hours start at the same moment.
    """
    return moment.replace(minute=0, second=0, microsecond=0)


def hours_between(start: datetime, end: datetime) -> list[datetime]:
    """Every hour start from start's hour up to and including end's hour."""
    hours = []
    current = floor_hour(start)
    while current <= end:
        hours.append(current)
        current += timedelta(hours=1)
    return hours
