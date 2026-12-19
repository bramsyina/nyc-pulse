# NYC Pulse

A live dashboard of how New York moves right now, styled as a retro amber LED
departure board. So far it covers the subway:

- the next trains at any station, in New York time
- every line: trains running, how far apart they are versus normal, and a
  **SLOW** flag when gaps are 1.5x normal or worse
- MTA service alerts (planned work, suspensions, delays)
- a page per line with a "today vs normal" chart
- a JSON API

Citi Bike, weather and events follow in later weeks.

## How it works

```
MTA subway feeds (every 60 s) ─┐
MTA service alerts (2 min)     ├─> fetcher ──> database ──> Flask website + JSON API
MTA timetable (weekly)         ┘       │                     (reloads every 30 s)
                                       └─ every 5 min: settled arrivals -> gaps -> hourly summary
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
   compared with normal. At 1.5x or more it's flagged. All thresholds live in
   [`nyc_pulse/thresholds.py`](nyc_pulse/thresholds.py).

## Run it on Windows

You need Python 3.11 or newer. In PowerShell, from the project folder:

```powershell
python -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
```

Leave `DATABASE_URL` in `.env` empty to use a local SQLite file
(`data/nyc_pulse.db`, created automatically).

Then open **two** PowerShell windows, activate the venv in both
(`.\venv\Scripts\Activate.ps1`), and run one program in each:

```powershell
python -m nyc_pulse.fetcher
```

```powershell
python -m nyc_pulse.web
```

Open <http://127.0.0.1:5000>. The fetcher prints one line per minute, plus
notes from its slower jobs:

```
10:17:04 NY | 8/8 feeds ok | 487 trips | 10070 arrivals | 0 delay alerts | 2.7s | gaps +152
```

On its first run it also downloads the timetable (about 6 MB, a few seconds).
Gap numbers and the SLOW flag appear once the fetcher has been running for
30 minutes without a break; before that there isn't enough to judge.

Other commands:

```powershell
python -m nyc_pulse.fetcher --once      # every job once, then stop
python -m nyc_pulse.fetcher.schedule    # re-download the timetable now
```

## Settings (`.env`)

| Name | What it does |
| --- | --- |
| `DATABASE_URL` | Empty = local SQLite. For PostgreSQL: `postgresql://user:password@host:5432/nyc_pulse` |
| `NORMAL_SOURCE` | `schedule` (default) or `history`. With `history`, "normal" becomes our own median for that weekday and hour once there are 2 weeks of it, and falls back to the timetable until then. |
| `POSTGRES_PASSWORD` | Only for `docker compose`: the password of its database container. |

## JSON API

All times are UTC in ISO 8601 (`2026-12-19T15:20:41Z`). All gaps are in seconds.

### `GET /api/lines`

Every line with trains running, gap versus normal, the worse-than-usual flag and
active alerts. `worse_than_usual` is `null` when there isn't enough data to judge.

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
        "recent_median_seconds": 450, "sample_size": 212,
        "normal_seconds": 420, "normal_source": "schedule",
        "ratio": 1.07, "worse_than_usual": false
      },
      "worse_than_usual": false,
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
  "line": "A", "hours": 24, "bucket_minutes": 15, "normal_source": "schedule",
  "points": [
    { "start": "2026-12-19T15:00:00Z", "median_gap_seconds": 540, "normal_gap_seconds": 600, "gaps_measured": 48 }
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

## Tests

```powershell
python -m pytest
```

The tests run offline on real MTA feeds saved in `tests/fixtures/`. They use a
fresh SQLite file per test. To run them on PostgreSQL instead, point
`TEST_DATABASE_URL` at an **empty test database** (the tests drop all tables):

```powershell
$env:TEST_DATABASE_URL = "postgresql://user:password@localhost:5432/nyc_pulse_test"; python -m pytest
```

GitHub Actions ([`.github/workflows/ci.yml`](.github/workflows/ci.yml)) runs
the tests on SQLite and on PostgreSQL 17 on every push, and builds the
Docker image.

## Docker

`docker-compose.yml` runs PostgreSQL, the fetcher and the website together.
Put `POSTGRES_PASSWORD=<letters and digits>` in `.env`, then:

```powershell
docker compose up --build
```

The website is then on <http://localhost:8000>. The image's default command
is the website (gunicorn, port `$PORT`, default 8000); the fetcher runs the
same image with `python -m nyc_pulse.fetcher`.

## Project layout

```
nyc_pulse/
  config.py          settings from .env, New York time zone
  thresholds.py      every tweakable number: "worse than usual", retention, ...
  timeutil.py        hour of the week (New York time) and friends
  lines.py           every line, its MTA feed and our own badge colors
  db.py              SQLAlchemy tables
  fetcher/
    run.py           the 60-second loop and the timed jobs
    parse.py         subway feed bytes -> trips, arrivals, delay alerts
    store.py         upsert a parsed feed into the database
    history.py       settled arrivals -> headways -> hourly summary; cleanup
    schedule.py      MTA timetable -> normal gap per line, direction, hour
    service_alerts.py MTA service alerts
  web/
    __init__.py      the Flask app
    pages.py         the board and the line pages
    api.py           the JSON API
    queries.py       trains, stations, arrivals
    gaps.py          gaps now versus normal, gap history
    alerts.py        active service alerts, our badges in alert text
    chart.py         the today-vs-normal chart
    templates/, static/
tests/               pytest tests and saved feeds
```

## How times work

All times are stored in UTC and shown in New York time
(`America/New_York` via `zoneinfo`, with the `tzdata` package on Windows).
The `nyct-gtfs` library converts feed times to the computer's own time zone,
so the parser reads the raw UTC timestamps instead. "Hour of the week" for
normal gaps is always New York time (Monday 0:00 = 0).

## Credits and licenses

- Subway data, service alerts and timetable from the MTA
  ([developer resources](https://www.mta.info/developers)). This project is not
  affiliated with or endorsed by the MTA. Line badges and colors are our own.
- Feeds are read with [nyct-gtfs](https://github.com/Andrew-Dickinson/nyct-gtfs) (MIT).
- Font: [Doto](https://github.com/oliverlalan/Doto), SIL Open Font License 1.1
  (see `nyc_pulse/web/static/fonts/OFL.txt`).
- Code: MIT License (see `LICENSE`).
