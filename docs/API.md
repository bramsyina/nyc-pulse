# The API

What's public, what isn't, and what the answers look like.

[Back to the README](../README.md)

## JSON API

The map has three more endpoints, made for the map page itself:
`/api/map/lines` (track pieces with colors, as GeoJSON, cached for an hour),
`/api/map/stations` (GeoJSON, an hour) and `/api/map/trains` (every live
train's last and next station with times, 10 seconds). Before the timetable
has been read they answer 503. Cloudflare only caches JSON with a Cache Rule;
see docs/DEPLOY.md.

The bike and weather layers have their own endpoints under `/api/bikes/` and
`/api/weather/`, but those exist only to draw this map and aren't a public API.
Citi Bike's data policy doesn't allow re-hosting its data as a dataset of its
own, so there's no export and no history endpoint; the history stays on the
server.

The buses (`/api/map/buses/...`, `/api/map/bus/...`, `/api/map/bus-stops/...`) and the corridors (`/api/map/corridors`,
`/api/map/corridor-speeds`) are for this map only too. The one thing to download is [`/corridors.csv`](https://nycpulse.dev/corridors.csv):
our own summary of the official speeds, whose terms allow it.

`/api/events` is the same kind of endpoint: the next two weeks of events for
this map, cached for 5 minutes, 503 until the first list is in.

In the public endpoints below, all times are UTC in ISO 8601 (`2026-12-19T15:20:41Z`). All gaps are in seconds.

Errors are JSON too: `{"error": "Not found"}`, with status 400 (bad parameter,
the message says which), 404 (unknown line, station or path), 405 (only GET is
allowed) or 429 (more than 60 API requests a minute; `Retry-After` says when
to try again).

### `GET /api/lines`

Every line with trains running, gap versus normal, the worse-than-usual flag,
the wait since the last train per direction, and active alerts.
`worse_than_usual` is `null` when there isn't enough data to judge.
`waits` only lists directions the timetable says are running now, and
`no_trains_too_long` is `true` when one of them has waited too long.

```json
{
  "generated_at": "2026-12-19T15:19:47Z",
  "window_minutes": 30,
  "worse_than_usual_factor": 1.5,
  "lines": [
    {
      "id": "1", "label": "1", "name": "Broadway-7 Av local",
      "has_data": true, "trains_running": 15, "trips_starting_soon": 12, "delayed_trips": 0,
      "gap": {
        "recent_median_seconds": 492, "sample_size": 192,
        "normal_seconds": 420, "normal_source": "schedule",
        "ratio": 1.17, "worse_than_usual": false
      },
      "worse_than_usual": false,
      "no_trains_too_long": false,
      "waits": [
        { "direction": "N", "toward": "Van Cortlandt Park-242 St", "seconds_since_last_train": 186,
          "normal_gap_seconds": 420, "limit_seconds": 1260, "too_long": false }
      ],
      "alerts": [{ "id": "lmm:planned_work:36269", "type": "Reduced Service", "title": "[1] runs every 8 minutes" }]
    }
  ]
}
```

### `GET /api/lines/<line>/history?hours=24`

Median gap per time bucket plus the normal gap for that bucket. `hours` goes
from 1 to 168. Buckets are 15 minutes up to 48 hours, 1 hour beyond that.
Unknown line: 404. Bad `hours`: 400.

```json
{
  "line": "L", "hours": 24, "bucket_minutes": 15, "normal_source": "schedule",
  "points": [
    { "start": "2026-12-19T15:00:00Z", "median_gap_seconds": 403, "normal_gap_seconds": 285, "gaps_measured": 6 }
  ]
}
```

### `GET /api/stations/<id>/arrivals`

The next trains at a station (station ids are the MTA's, e.g. `127` = Times Sq-42 St
on the 1 2 3; the board's dropdown shows them).

```json
{
  "station": { "id": "127", "name": "Times Sq-42 St" },
  "generated_at": "2026-12-19T15:19:48Z",
  "arrivals": [
    { "line": "2", "label": "2", "headsign": "Flatbush Av-Brooklyn College",
      "arrival_time": "2026-12-19T15:23:16Z", "minutes": 3, "delayed": false }
  ]
}
```

### `GET /api/alerts?line=A`

Active MTA service alerts, most serious first. `line` is optional. Text is the
MTA's own; `[A]` in it means the A line.

```json
{
  "alerts": [
    { "id": "lmm:planned_work:36393", "type": "Planned - Part Suspended",
      "title": "In Upper Manhattan, no [A] between 168 St and 207 St",
      "description": "...", "period": "Dec 18 - 21, Fri 11:45 PM to Mon 5:00 AM",
      "lines": ["A"], "updated_at": "2026-12-18T21:14:00Z" }
  ]
}
```

### `GET /health`

For uptime monitors. `200` when the database answers and the newest stored
feed is under 5 minutes old, `503` otherwise. It says nothing more than this:

```json
{ "status": "ok", "database": "ok", "last_fetch_seconds_ago": 23 }
```

`status` is `ok`, `stale` (no recent data: the fetcher or the MTA is down) or
`error` (database unreachable).
