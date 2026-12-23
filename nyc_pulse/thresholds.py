"""Every number you might want to tweak, in one place.

Change a value here and both the fetcher and the website pick it up after a
restart. NORMAL_SOURCE can also be set in .env.
"""

import os
from datetime import timedelta

# --- "Worse than usual" -----------------------------------------------------

# A line is worse than usual when its median gap is at least this many times
# the normal gap.
WORSE_THAN_USUAL_FACTOR = 1.5

# How far back we look to judge "right now".
RECENT_WINDOW = timedelta(minutes=30)

# With fewer gaps than this in the recent window we don't judge at all:
# a single long gap shouldn't turn a whole line red.
MIN_GAPS_FOR_VERDICT = 6

# What "normal" means:
#   "schedule": the gap the MTA timetable promises for that line, direction
#               and hour of the week (the default)
#   "history":  our own median for that weekday and hour, once we have at
#               least HISTORY_WEEKS_NEEDED weeks of it; until then we fall
#               back to the schedule
NORMAL_SOURCE = os.environ.get("NORMAL_SOURCE", "schedule").strip() or "schedule"
HISTORY_WEEKS_NEEDED = 2
HISTORY_WEEKS_USED = 8  # look back at most this many weeks

# --- "No trains for 22 min" -------------------------------------------------
# A suspended or stuck line has no gaps to measure, so we also watch the wait
# since the last train, per line and direction. It's flagged when the wait is
# at least NO_TRAIN_FACTOR x the normal gap AND at least NO_TRAIN_MIN_WAIT.
NO_TRAIN_FACTOR = 3
NO_TRAIN_MIN_WAIT = timedelta(minutes=15)

# New York hours in which we never flag a long wait: night service is sparse
# and irregular. range(0, 6) = midnight to 5:59 AM.
NIGHT_HOURS = range(0, 6)

# The wait is the median over the line's platforms, so a branch or a skipped
# station can't trigger it alone. Platforms count if the line served them
# within this lookback.
PLATFORM_LOOKBACK = timedelta(hours=3)

# --- Turning predictions into real arrivals ---------------------------------

# A stop drops out of the feed when the train leaves it. We only trust the
# last prediction as a real arrival if it was due no later than this after we
# last saw it. Otherwise the trip was probably cancelled or cut short.
SETTLE_TOLERANCE = timedelta(minutes=3)

# The other direction: if we kept seeing a stop for longer than this after
# its predicted time, the prediction was stale (a train waiting to start its
# trip often keeps an old departure time), so we don't trust it.
MAX_DWELL = timedelta(minutes=10)

# If we didn't fetch a feed for longer than this (fetcher off, feed down), we
# can't know which trains came in between, so gaps across that pause are skipped.
MAX_FETCH_GAP = timedelta(minutes=3)

# Two "arrivals" of the same line at the same platform closer than this are
# almost always one train listed twice, not a real gap.
MIN_REAL_GAP = timedelta(seconds=30)

# --- How long we keep data ---------------------------------------------------

RAW_KEEP_DAYS = 3  # trips, stop arrivals, fetch runs, trip delay alerts
HEADWAY_KEEP_DAYS = 7  # one row per train per platform; the biggest table
# The hourly summary and the scheduled gaps are small and kept forever.

# How often the fetcher re-downloads the MTA timetable for "normal".
SCHEDULE_REFRESH_DAYS = 7

# --- Health check ------------------------------------------------------------

# /health answers 503 when the newest stored feed is older than this.
HEALTH_MAX_FETCH_AGE = timedelta(minutes=5)

# --- Citi Bike and weather (week 4) -------------------------------------------

BIKE_SNAPSHOT_KEEP_DAYS = 7  # a row each time a station's numbers change
CORRIDOR_SPEEDS_KEEP_DAYS = 400  # our own bus speeds: 50 small rows per hour, a bit over a year
BIKE_HOURLY_KEEP_DAYS = 42  # hourly summaries per station: six weeks of "usual"
BIKE_FEW = 2  # a station with this many bikes or fewer shows as "few bikes"
# "Emptier than usual": at most half the usual bikes for this hour of the week,
# and at least this many fewer. Needs this many earlier weeks of data.
BIKE_USUAL_MIN_DIFFERENCE = 3
BIKE_USUAL_MIN_WEEKS = 3

# Bike or radar data older than this is shown as "not live" on the map.
STALE_AFTER = timedelta(minutes=15)

# --- Live buses (week 6) --------------------------------------------------------

# From one minute behind the map always says how old the buses are (MTA's terms ask
# for that); from here on it also says they aren't live.
BUS_NOT_LIVE_AFTER = timedelta(minutes=3)
# Arrival times older than this aren't shown at all: we go by position instead.
BUS_TIMES_TRUSTED = timedelta(minutes=4)
