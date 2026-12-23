# How NYC Pulse works

From the outside feeds to the screen, and how a "gap" is measured.

[Back to the README](../README.md)

## How it works

```
MTA subway feeds (every 60 s) ─┐
MTA service alerts (2 min)     │
MTA timetable (weekly)         ├─> fetcher ──> database ──> Flask website + JSON API
Citi Bike GBFS (feed's 60 s)   │       │                     (reloads every 30 s)
NOAA MRMS radar (4 min)        │       └─ every 5 min: settled arrivals -> gaps -> hourly summary
NWS hourly forecasts (30 min)  │
NYC Parks and permits (6 h)    │
MTA Bus Time (every 30 s)      │       (buses run on their own thread, so slow subway feeds never hold them up)
MTA bus speeds (monthly)      ─┘

NYC Open Data, NYC Parks,      ──> city build (monthly) ──> tile files ──> Caddy ──> the map
OpenStreetMap (New Jersey)
```

The **fetcher** and the **website** are two separate programs. The website
only reads from the database, so a slow MTA feed never makes the page slow.

1. **Live trains.** Every minute the fetcher stores every trip and its
   predicted arrival at every stop ahead.
2. **Real arrivals.** When a train leaves a stop, that stop drops out of the
   feed. The last prediction we saw is then a "settled" arrival.
3. **Gaps (headways).** Every 5 minutes the fetcher sorts the settled arrivals
   per line and platform. The time between neighbours is the gap riders
   waited. Gaps are only counted while the feed was fetched without a break.
   Otherwise an outage on our side would look like a 60-minute gap.
4. **Hourly summary.** Per line, direction and hour: train count, median gap
   and 90th-percentile gap. Kept forever; the raw data is deleted after
   3 days and the gaps after 7, so the database stays small.
5. **Normal.** The fetcher downloads the MTA timetable once a week and
   works out the scheduled gap for every line, direction and hour of the week.
6. **Worse than usual.** A line's median gap over the last 30 minutes is
   compared with normal. At 1.5x or more it's flagged.
7. **No trains.** A suspended line has no gaps to measure, so we also track
   the wait *since the last train*: for every platform of a line, how long ago
   its last train came, and the median over the platforms (so half the line
   must be waiting). At 3x the normal gap and at least 15 minutes it's
   flagged, but never at night, never when the timetable has no service, and
   not in the first or last hour of service. The fetcher keeps the last train
   per platform in a small table, updated every minute.

All thresholds live in [`nyc_pulse/thresholds.py`](../nyc_pulse/thresholds.py).

## How times work

All times are stored in UTC and shown in New York time
(`America/New_York` via `zoneinfo`, with the `tzdata` package on Windows).
The `nyct-gtfs` library converts feed times to the computer's own time zone,
so the parser reads the raw UTC timestamps instead. "Hour of the week" for
normal gaps is always New York time (Monday 0:00 = 0).
