# NYC Pulse

**Live: [nycpulse.dev](https://nycpulse.dev)**

A live dashboard of how New York moves right now. The homepage is a tilted 3D
map of the city in two worlds, with every subway train moving on it:

- **Underground**: the network as a giant amber LED board, glowing dot-trail
  lines in our own colors, stations as rings, dim building outlines.
- **Street level**: a bright, glassy "Frutiger Aero" New York with white and
  teal towers, green parks, turquoise water and live times at big stations.
- One button switches worlds with a "descend / rise" transition.

![Underground](docs/screens/underground-desktop.jpg)
![Street level](docs/screens/street-desktop.jpg)

The departure board lives at [`/board`](https://nycpulse.dev/board):

- the next trains at any station, in New York time
- every line: trains running, how far apart they are versus normal, and a
  **SLOW** flag when gaps are 1.5x normal or worse
- a **NO TRAINS 22 MIN** flag when a line is suspended or stuck
- MTA service alerts (planned work, suspensions, delays)
- a page per line with a "today vs normal" chart
- a JSON API and a `/health` check for uptime monitoring

Citi Bike, weather and events follow in later weeks. It's built to run as a
real public service: see [SECURITY.md](SECURITY.md) for how it's protected and
[docs/DEPLOY.md](docs/DEPLOY.md) for how it goes online.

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
   compared with normal. At 1.5x or more it's flagged.
7. **No trains.** A suspended line has no gaps to measure, so we also track
   the wait *since the last train*: for every platform of a line, how long ago
   its last train came, and the median over the platforms (so half the line
   must be waiting). At 3x the normal gap and at least 15 minutes it's
   flagged, but never at night, never when the timetable has no service, and
   not in the first or last hour of service. The fetcher keeps the last train
   per platform in a small table, updated every minute.

All thresholds live in [`nyc_pulse/thresholds.py`](nyc_pulse/thresholds.py).

## The map

**Mini trains.** The MTA feed says when each train should reach its next
stops, not where it is. For every live train the server works out the station
it last passed, the next one, and when it left and arrives
([`web/trains.py`](nyc_pulse/web/trains.py)). The browser then slides a small
train along the real track between those two stations, 60 times a second, and
corrects it every 20 seconds by gliding (never jumping) to the new estimate.
The positions are estimates, and the map says so.

**Track shapes.** Once a week the fetcher downloads the MTA timetable anyway.
From it, [`fetcher/map_data.py`](nyc_pulse/fetcher/map_data.py) cuts every
line's shape into pieces from station to station (stored once, even when six
lines share a track), simplifies them to a few meters, and stores them with the
stations and the usual running times in the `map_layers` table: about 300 KB
in all.

**Base map.** Streets, water, parks and buildings come as vector tiles from
[OpenFreeMap](https://openfreemap.org) (OpenStreetMap data). The two worlds
are our own style files in `static/map/styles/`; the map library is
[MapLibre GL JS](https://maplibre.org), self-hosted in `static/vendor/`.
Labels use our own fonts, turned into map glyphs by `scripts/build_glyphs.py`.

**Warnings.** Lines that are worse than usual or have had no trains for too
long glow red and pulse slowly; a chip at the bottom names them.

**Clicks.** A station opens its LED arrivals board; a line lights up and
links to its line page.

**Graphics.** *GFX* switches between High and Low (lower tilt, no glow or
trails, lower resolution, 30 fps). Phones start on Low. Animation stops while
the tab is hidden, and with "reduce motion" switched on the worlds simply
crossfade.

**Taste tests.** Add `?dev` (or `?look=...`) to the address to get a small
panel with the three style choices:

| Choice | Options | Example |
| --- | --- | --- |
| Underground buildings | `dotted` (default), `ghost`, `bare` | `/?look=ghost` |
| Street palette | `vivid` (default), `pastel` | `/?look=pastel` |
| Mini trains | `capsule` (default), `spark` | `/?look=spark` |

Combine them with commas: `/?look=ghost,pastel,spark`. On a dev machine,
`/?dev&flag=G,L` also pretends the G and L have problems, to see the warning
look.

<p>
<img src="docs/screens/underground-station.jpg" alt="Underground with a station board" width="49%">
<img src="docs/screens/street-phone.jpg" alt="Street level on a phone" width="24%">
<img src="docs/screens/underground-phone.jpg" alt="Underground on a phone" width="24%">
</p>

## Run it on Windows

You need Python 3.11 or newer. In PowerShell, from the project folder:

```powershell
python -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
Copy-Item .env.example .env
```

(`requirements-dev.txt` is everything in `requirements.txt`, which is what the
live site installs, plus what the tests need on top.)

Leave `DATABASE_URL` in `.env` empty to use a local SQLite file
(`data/nyc_pulse.db`, created automatically). The fetcher creates or updates
the tables when it starts (see "Database migrations" below).

Then open **two** PowerShell windows, activate the venv in both
(`.\venv\Scripts\Activate.ps1`), and run one program in each:

```powershell
python -m nyc_pulse.fetcher
```

```powershell
python -m nyc_pulse.web
```

Open <http://127.0.0.1:5000> for the map and <http://127.0.0.1:5000/board>
for the departure board. The map's subway layer appears once the fetcher has
read the timetable (on its first run, a few seconds after it starts). The
fetcher prints one line per minute, plus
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
python -m nyc_pulse.migrate             # create or update the tables (the fetcher does this too)
```

## Settings (`.env`)

| Name | What it does |
| --- | --- |
| `DATABASE_URL` | Empty = local SQLite. For PostgreSQL: `postgresql://user:password@host:5432/nyc_pulse` |
| `NORMAL_SOURCE` | `schedule` (default) or `history`. With `history`, "normal" becomes our own median for that weekday and hour once there are 2 weeks of it, and falls back to the timetable until then. |
| `POSTGRES_PASSWORD` | Only for `docker compose`: the password of its database container. |
| `TRUSTED_PROXIES` | Empty on your PC. Online: the private addresses our own proxy (Caddy) connects from, so the app may believe its `X-Real-IP` header. Set in `docker-compose.prod.yml`. |

Production settings are listed in [`.env.production.example`](.env.production.example).

## JSON API

The map has three more endpoints, made for the map page itself:
`/api/map/lines` (track pieces with colors, as GeoJSON, cached for an hour),
`/api/map/stations` (GeoJSON, an hour) and `/api/map/trains` (every live
train's last and next station with times, 10 seconds). Before the timetable
has been read they answer 503. Cloudflare only caches JSON with a Cache Rule;
see docs/DEPLOY.md.

All times are UTC in ISO 8601 (`2026-12-19T15:20:41Z`). All gaps are in seconds.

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

## Database migrations

The tables are created and changed by **migrations**: small numbered scripts
in [`nyc_pulse/migrations/versions/`](nyc_pulse/migrations/versions/), made
with Alembic. The database remembers which ones it already has, so
`python -m nyc_pulse.migrate` only applies new ones. The fetcher runs it when
it starts, and Docker runs it as a one-off `migrate` service before the
website and the fetcher start.

When you change a table in `nyc_pulse/db.py`, write a migration for it:

```powershell
alembic revision --autogenerate -m "add a column for ..."
```

Then read the new file in `nyc_pulse/migrations/versions/` and check it. A
test fails if the migrations and the models don't build exactly the same tables.

## Tests

```powershell
python -m pytest
```

The tests run offline on real MTA feeds saved in `tests/fixtures/`. They use a
fresh SQLite file per test. The map's train motion (`static/map/motion.js`) is
tested in JavaScript itself: `tests/test_motion.py` runs it in V8 through the
`mini-racer` package, so no Node.js is needed. To run them on PostgreSQL instead, point
`TEST_DATABASE_URL` at an **empty test database** (the tests drop all tables):

```powershell
$env:TEST_DATABASE_URL = "postgresql://user:password@localhost:5432/nyc_pulse_test"; python -m pytest
```

GitHub Actions ([`.github/workflows/ci.yml`](.github/workflows/ci.yml)) runs on
every push:

- the tests on SQLite and on PostgreSQL 17
- pip-audit: our Python packages against known vulnerabilities
- the Docker image build
- the production setup end to end: shellcheck on the scripts, `scripts/deploy.sh`
  with a throwaway certificate, HTTPS through Caddy, security headers,
  redirects, which ports are open, and a backup-and-restore round trip

[CodeQL](.github/workflows/codeql.yml) scans the code for security bugs, and
Dependabot opens pull requests for outdated packages.

## Docker

`docker-compose.yml` runs PostgreSQL, the migrations, the fetcher and the
website together on your own computer.
Put `POSTGRES_PASSWORD=<letters and digits>` in `.env`, then:

```powershell
docker compose up --build
```

The website is then on <http://localhost:8000>. The image's default command
is the website (gunicorn, port `$PORT`, default 8000); the fetcher runs the
same image with `python -m nyc_pulse.fetcher`.

For the live server there's [`docker-compose.prod.yml`](docker-compose.prod.yml):
Caddy in front with HTTPS, nothing else reachable from outside, nightly
backups. [docs/DEPLOY.md](docs/DEPLOY.md) is the step-by-step runbook.

## Project layout

```
nyc_pulse/
  config.py          settings from .env, New York time zone
  thresholds.py      every tweakable number: "worse than usual", retention, ...
  timeutil.py        hour of the week (New York time) and friends
  lines.py           every line, its MTA feed and our own badge colors
  db.py              SQLAlchemy tables
  migrate.py         python -m nyc_pulse.migrate: create or update the tables
  migrations/        Alembic migrations, one file per change to the tables
  fetcher/
    run.py           the 60-second loop and the timed jobs
    parse.py         subway feed bytes -> trips, arrivals, delay alerts
    store.py         upsert a parsed feed into the database
    history.py       settled arrivals -> headways, last trains, hourly summary; cleanup
    schedule.py      MTA timetable -> normal gap per line, direction, hour (and the map data)
    map_data.py      MTA timetable -> track pieces, stations and running times for the map
    service_alerts.py MTA service alerts
  web/
    __init__.py      the Flask app
    pages.py         the map (/), the board (/board) and the line pages
    api.py           the JSON API
    map_api.py       /api/map/*: track, stations and train positions for the map
    trains.py        where each live train is: last station, next station, times
    queries.py       trains, stations, arrivals
    gaps.py          gaps now versus normal, gap history
    waits.py         wait since the last train ("no trains for 22 min")
    health.py        /health for uptime monitoring
    security.py      security headers, rate limits, safe error pages
    client_ip.py     the visitor's real IP, trusting Cloudflare only when it's really Cloudflare
    rate_limit.py    at most N requests per minute per visitor
    alerts.py        active service alerts, our badges in alert text
    chart.py         the today-vs-normal chart
    templates/, static/
    static/map/      the map page: app.js, trains.js (our WebGL mini trains), map.css,
                     styles/ (the two worlds), glyphs/ (our fonts for map labels), icons/
    static/vendor/   MapLibre GL JS, pinned, with its license
tests/               pytest tests and saved feeds
deploy/              Caddyfile; certs/ holds the certificate on the server (never committed)
scripts/             server setup, deploy, backup, restore; build_glyphs.py (map label fonts)
docs/screens/        screenshots for this README
docs/DEPLOY.md       the runbook for going online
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
- Fonts: [Doto](https://github.com/oliverlalan/Doto) and
  [Nunito](https://github.com/googlefonts/nunito), both SIL Open Font License 1.1
  (see `nyc_pulse/web/static/fonts/OFL.txt` and `OFL-Nunito.txt`).
- Map data © [OpenStreetMap](https://www.openstreetmap.org/copyright)
  contributors; tiles by [OpenFreeMap](https://openfreemap.org) and
  [OpenMapTiles](https://openmaptiles.org). The map styles are our own.
- Map library: [MapLibre GL JS](https://maplibre.org) 6.23.0, BSD-3-Clause
  (see `nyc_pulse/web/static/vendor/maplibre-gl-6.23.0/LICENSE.txt`).
- Code: MIT License (see `LICENSE`).
