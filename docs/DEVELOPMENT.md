# Running and changing NYC Pulse

Setup, settings, database, tests, Docker and where everything lives.

[Back to the README](../README.md)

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

### Build the city (optional)

The buildings and trees need our own tiles. All of New York takes about 20 minutes and
about 200 MB of downloads; a small area is much quicker:

```powershell
python -m nyc_pulse.city.build --area=-74.02,40.70,-73.96,40.78   # Midtown and downtown
python -m nyc_pulse.city.build                                    # the whole city
python -m nyc_pulse.city.build --list                             # versions on disk
```

They land in `data/tiles/` and the map uses them at once.

## Settings (`.env`)

| Name | What it does |
| --- | --- |
| `DATABASE_URL` | Empty = local SQLite. For PostgreSQL: `postgresql://user:password@host:5432/nyc_pulse` |
| `NORMAL_SOURCE` | `schedule` (default) or `history`. With `history`, "normal" becomes our own median for that weekday and hour once there are 2 weeks of it, and falls back to the timetable until then. |
| `MTA_BUS_API_KEY` | Live buses. A [free key from MTA](https://bustime.mta.info/wiki/Developers/Index). Without it everything else works, only the live buses stay away. Only the fetcher reads it. |
| `POSTGRES_PASSWORD` | Only for `docker compose`: the password of its database container. |
| `TRUSTED_PROXIES` | Empty on your PC. Online: the private addresses our own proxy (Caddy) connects from, so the app may believe its `X-Real-IP` header. Set in `docker-compose.prod.yml`. |

Production settings are listed in [`.env.production.example`](../.env.production.example).

## Database migrations

The tables are created and changed by **migrations**: small numbered scripts
in [`nyc_pulse/migrations/versions/`](../nyc_pulse/migrations/versions/), made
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

GitHub Actions ([`.github/workflows/ci.yml`](../.github/workflows/ci.yml)) runs on
every push:

- the tests on SQLite and on PostgreSQL 17
- pip-audit: our Python packages against known vulnerabilities
- the Docker image build
- the production setup end to end: shellcheck on the scripts, `scripts/deploy.sh`
  with a throwaway certificate, HTTPS through Caddy, security headers,
  redirects, which ports are open, and a backup-and-restore round trip

[CodeQL](../.github/workflows/codeql.yml) scans the code for security bugs, and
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

For the live server there's [`docker-compose.prod.yml`](../docker-compose.prod.yml):
Caddy in front with HTTPS, nothing else reachable from outside, nightly
backups. [docs/DEPLOY.md](DEPLOY.md) is the step-by-step runbook.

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
    bikes.py         Citi Bike GBFS -> stations, status, snapshots, hourly summary
    weather.py       NOAA MRMS radar -> wet cells; NWS hourly forecasts per borough
    events.py        the event sources -> one clean list in the database
    buses.py         MTA Bus Time and the bus timetable, on its own thread, with its waiting rules
    corridors.py     speeds on the 50 corridors: our own per hour, and new official months
    grib.py          a small reader for MRMS's GRIB2 files
    polite.py        downloads that ask "changed since last time?" (ETag / Last-Modified)
  events/            one module per event source (parks.py, permits.py), plus places.py (pins),
                     merge.py (duplicates) and links.py (which links we trust)
  buses/             everything about buses that isn't downloading or drawing:
                     feed.py, timetable.py, paths.py, tracking.py (positions -> places on a route), cells.py (map squares),
                     corridors.py (the 50), speeds.py (the fair comparison), measure.py (our own speed),
                     data/ (the corridors' lines and official speeds, made by the scripts below)
  redact.py          keeps keys and passwords out of the logs
  areas.py           the 300 m hexagons bikes are grouped in
  city/
    build.py         python -m nyc_pulse.city.build: the monthly tile build
    sources.py       the downloads: NYC Open Data and Overpass (OpenStreetMap)
    classify.py      a building's style (era and type) and height
    trees.py         a tree's size, shape and green
    canopy.py        the park woods file and its filler trees
    tiles.py         map squares, levels of detail, simplifying
    mvt.py           writes (and reads) Mapbox Vector Tiles
    data/            park_canopy.bin
  web/
    __init__.py      the Flask app
    pages.py         the map (/), the board (/board) and the line pages
    api.py           the JSON API
    map_api.py       /api/map/*: track, stations and train positions for the map
    bikes_api.py     /api/bikes/*: stations and status for the map (not a public API)
    weather_api.py   /api/weather/now: radar cells and forecasts for the map
    buses_api.py     /api/map/buses, bus, bus-stops: for the map
    corridor_pages.py /corridors, one page each, the method and the CSV; corridor_data.py prepares the numbers
    corridors_api.py /api/map/corridors and corridor-speeds, for the map
    events_api.py    /api/events: what's on, for the map
    city_api.py      /api/map/city: which tile set is live (and the tiles, when there's no Caddy)
    pwa.py           the app manifest, the service worker, /offline, the favicon
    service_worker/  sw.js, the service worker itself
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
    static/map/      the map page: app.js, trains.js (our WebGL mini trains), bikes.js,
                     weather.js, sky.js and skylayer.js (shadows, rain, snow), city.js and forest.js
                     (buildings and trees), water.js, buses.js, buslayer.js and busmotion.js,
                     corridors.js, events.js,
                     whatson.js and eventart.js (what's on), connections.js, layers.js, landing.js, install.js, map.css,
                     styles/ (the two worlds), glyphs/ (our fonts for map labels), icons/
    static/icons/    our app icons (made by scripts/build_icons.py)
    static/vendor/   MapLibre GL JS, pinned, with its license
tests/               pytest tests and saved feeds
deploy/              Caddyfile; certs/ holds the certificate on the server (never committed)
scripts/             server setup, deploy, backup, restore; build_glyphs.py (map label fonts),
                     build_icons.py (app icons), build-tiles.sh (the city on the server),
                     build_park_canopy.py (the park woods file), build_corridors.py and
                     build_corridor_speeds.py (the 50 corridors: their lines and official speeds)
docs/screens/        screenshots for this README
docs/DEPLOY.md       the runbook for going online
docs/BUSES.md        the bus research: sources, terms, tests, results and what we don't know
```
