# NYC Pulse

**Live: [nycpulse.dev](https://nycpulse.dev)**

A live dashboard of how New York moves right now. The homepage is a tilted 3D
map of the city in two worlds, with every subway train moving on it:

- **Underground**: the network as a giant amber LED board, glowing dot-trail
  lines in our own colors, stations as rings, dim building outlines.
- **Street level**: a bright, glassy "Frutiger Aero" New York with white and
  teal towers, brick blocks and brownstone rows. Every building in the city
  stands there with its real outline and height, every street tree where it
  really grows, the water shimmers, and little clouds drift with the real
  wind: darker and wetter where the radar sees rain. Plus every Citi Bike
  station and live times at big stations.
- **What's on tonight**, in both worlds: tap an event for the nearest stations
  with their next trains, bikes around the corner and the weather when it starts.
- **Live buses** at street level: every bus on the road (about 3,000 on a weekday afternoon), each driving along its own route in its own direction.
- **The 50 bus corridors** where the city wants buses 20% faster: [a page with all 50](https://nycpulse.dev/corridors), their
  official speed before and after July 2026, and an honest "too early to tell" where the data can't say.
- **Connections:** when a line has a problem, its panel lists bikes close by, and
  says so when heavy rain or snow falls there too (as a separate fact, never as the cause).
- One button switches worlds with a "descend / rise" transition.
- On a phone it installs as an app (Share → Add to Home Screen on iPhone).

![Underground](docs/screens/underground-desktop.jpg)
![The whole city, calm from afar](docs/screens/city-calm.jpg)
![Manhattan and Brooklyn at street level](docs/screens/city.jpg)
![Tonight at street level](docs/screens/events-street.jpg)
![Rain clouds over Manhattan](docs/screens/rain-clouds.jpg)
<sub>The rain in this screenshot is simulated: it was dry when it was taken.</sub>

<p>
<img src="docs/screens/brownstones.jpg" alt="A brownstone street in Brooklyn" width="49%">
<img src="docs/screens/midtown.jpg" alt="Midtown" width="49%">
<img src="docs/screens/central-park.jpg" alt="Central Park" width="49%">
</p>

The departure board lives at [`/board`](https://nycpulse.dev/board):

- the next trains at any station, in New York time
- every line: trains running, how far apart they are versus normal, and a
  **SLOW** flag when gaps are 1.5x normal or worse
- a **NO TRAINS 22 MIN** flag when a line is suspended or stuck
- MTA service alerts (planned work, suspensions, delays)
- a page per line with a "today vs normal" chart
- a JSON API and a `/health` check for uptime monitoring

It's built to run as a real public service: see [SECURITY.md](SECURITY.md) for how it's protected and
[docs/DEPLOY.md](docs/DEPLOY.md) for how it goes online.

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

**Base map.** Streets, water and parks come as vector tiles from
[OpenFreeMap](https://openfreemap.org) (OpenStreetMap data). The two worlds
are our own style files in `static/map/styles/`; the map library is
[MapLibre GL JS](https://maplibre.org), self-hosted in `static/vendor/`.
Labels use our own fonts, turned into map glyphs by `scripts/build_glyphs.py`.

**Warnings.** Lines that are worse than usual or have had no trains for too
long glow red and pulse slowly; a chip at the bottom names them.

**Clicks.** A station opens its LED arrivals board; a line lights up and
links to its line page.

**Our own city.** Buildings and trees come from our own vector tiles, made by
[`nyc_pulse/city/build.py`](nyc_pulse/city/build.py): once a month it downloads
the city's building outlines and heights, each lot's age and type (PLUTO) and
every tree NYC Parks looks after, and cuts them into small files, one per map
square and zoom level.

- *Color by era and type* ([`classify.py`](nyc_pulse/city/classify.py)):
  brownstones, pre-war brick, cast-iron SoHo, limestone towers, teal glass,
  small homes, factories, civic buildings. It's a best guess from the year,
  the floors, the lot's class and the historic district.
- *Level of detail.* Zoomed out (10-13) buildings of a block that look alike
  melt into simple shapes; from zoom 14 it's every real outline. A tilted
  view mixes them: real buildings nearby, simple shapes towards the horizon.
- *Trees.* A soft green canopy from afar, from zoom 15 small glossy trees drawn
  by [`forest.js`](nyc_pulse/web/static/map/forest.js). Trees deep in the parks
  aren't recorded one by one, so there we plant filler trees where the city's
  2017 laser scan saw woods. Those spots are a 202 KB file in the repo
  (`nyc_pulse/city/data/park_canopy.bin`, made once by
  `scripts/build_park_canopy.py`), so they never move.
- *New Jersey's* waterfront isn't in the city's data; those buildings come from
  OpenStreetMap, in a plain style.

Without our tiles (a fresh checkout) the map simply shows OpenFreeMap's
buildings. To build them on your PC, see "Build the city" below.

**Layers.** *LAYERS* switches trains, bikes, buses, weather, events, buildings and trees on
and off, remembered on your device. Everything starts on.

**Graphics.** The same panel switches between High and Low (lower tilt, no glow
or trails, lower resolution, 30 fps; the water doesn't shimmer, far-away trees show as soft canopy,
and bike bubbles lose their halo). Phones start on
Low. Animation stops while
the tab is hidden, and with "reduce motion" switched on the worlds simply
crossfade.

**How heavy is it?** Measured with every layer on, in clear weather and in rain, on a
PC with an RTX 2070 and a 144 Hz screen. The phone column is a phone-sized
window on that same PC, so a real phone will be slower.

| | Desktop, High | Phone size, Low |
| --- | --- | --- |
| Frame rate while moving | 108-144 fps | 141-144 fps |
| JavaScript memory | 150-380 MB | 60-110 MB |
| First visit, underground (app, data, map) | | 1.3 MB |
| Rising to street level | | 2.4 MB, of which our city 0.5 MB |
| Then a tour of Manhattan, 7 stops | | 5.4 MB |

Events (week 5) add about 48 KB to the first visit (16 KB of code, 32 KB of data) and about
half a millisecond of drawing per frame at most, measured by drawing the same view with events on and off.

Buses and corridors add 21 KB of code and 15 KB of corridor data (compressed), then about 6 KB per map square of buses every
30 seconds, only up close. Drawing them costs at most half a millisecond per frame on that desktop and 0.4 at phone size.

City tiles stay in the browser for a year, so a second visit doesn't download them again.

**Taste tests.** Add `?dev` (or `?look=...`) to the address to get a small
panel with the style choices:

| Choice | Options | Example |
| --- | --- | --- |
| Underground buildings | `dotted` (default), `ghost`, `bare` | `/?look=ghost` |
| Street palette | `vivid` (default), `pastel` | `/?look=pastel` |
| City buildings | `era` (default), `soft`, `white` | `/?look=soft` |
| Water | `aqua` (default), `glass`, `lagoon` | `/?look=lagoon` |
| Mini trains | `capsule` (default), `spark` | `/?look=spark` |
| Citi Bike stations | `bubbles` (default), `pins`, `glow` | `/?look=pins` |
| Buses | `toy` (default), `paper`, `streak` | `/?look=paper` |
| Clouds | `puffy` (default), `sticker`, `painterly` | `/?look=painterly` |
| Event markers | `balloons` (default), `tickets`, `beams` | `/?look=tickets` |

Combine them with commas: `/?look=ghost,soft,lagoon,pins,painterly`. With `?dev`,
`&flag=G,L` also pretends the G and L have problems, and `&sky=rain`, `snow`,
`cloudy` or `clear` pretends that weather.

**Citi Bike.** Every minute (the feed's own pace) the fetcher reads Citi Bike's
public GBFS feed ([`fetcher/bikes.py`](nyc_pulse/fetcher/bikes.py)): bikes,
e-bikes and free docks at all ~2,500 stations in New York, Jersey City and
Hoboken. Up close each station is a glossy bubble with its bike count (from further away
only a small dot, so tonight's events stand out; empty and full ones stay big):
green when there are bikes, amber with only one or two, red when empty, violet
when full. Stations that aren't renting or taking bikes back get a calm grey
look and are left out of everything else. Zoomed out, the city turns into
small hexagons (300 m) colored by how many bikes the stations in them have.
Tapping a station shows its numbers and, after a few weeks of history, how
that compares with the usual number at this hour. Raw changes are kept for 7
days and hourly summaries for 6 weeks, on the server only.

**Weather.** Every 4 minutes the fetcher downloads NOAA's MRMS radar mosaic
(rain rate and rain/snow type on a 1 km grid, a GRIB2 file the fetcher reads
itself in [`fetcher/grib.py`](nyc_pulse/fetcher/grib.py)) and cuts out New York.
The browser puts little clouds over the wet cells
([`sky.js`](nyc_pulse/web/static/map/sky.js) decides where,
[`clouds.js`](nyc_pulse/web/static/map/clouds.js) draws them): the harder it
falls, the darker the cloud and the denser its streaks; snow clouds drop
flakes. White fair-weather clouds follow the forecast's words ("Mostly
Sunny") and drift with its wind; a clear sky has none. They fade when you zoom
in, and never catch a tap. A chip in the
corner shows the conditions and the next hours from the National Weather
Service for the borough you're looking at; underground it shrinks to a small
"above ground" chip.

**Events.** Four times a day the fetcher reads two city lists: NYC Parks' public
events and the city's event permits ([`nyc_pulse/events/`](nyc_pulse/events)).

- *Filtering.* Most permits are routine sports bookings; those are left out, and
  so are private or sensitive gatherings.
- *Placing.* Permits have no coordinates, only words like "Broadway between
  West 17 Street and West 18 Street". We look those up in the city's own street
  and park data. If the words don't match for sure, the event is listed
  without a pin.
- *Merging.* The same event in both lists becomes one. Cancelled events vanish,
  moved ones move, and past ones are deleted soon after they end.
- *On the map.* Glossy balloons at street level (tonight's glow), small LED signs
  at the nearest station underground. Busy spots become one marker with a number.
- *Getting there.* An event's panel shows the three nearest stations with live
  trains, bikes nearby and the forecast. Walking times are estimates.
- *TONIGHT* opens the list: by day, category and borough, by time or by what's
  nearby. "Nearby" asks for your location, uses it inside the browser only and
  never sends or saves it.

<p>
<img src="docs/screens/event-panel.jpg" alt="An event with its nearest trains, bikes and weather" width="49%">
<img src="docs/screens/events-underground.jpg" alt="Event signs at the stations underground" width="49%">
<img src="docs/screens/tonight-phone.jpg" alt="The Tonight list on a phone" width="24%">
</p>

**Connections.** The layers know a little about each other. The rules are small,
tested functions in [`static/map/connections.js`](nyc_pulse/web/static/map/connections.js):

- When a line is worse than usual or has no trains, its panel and the panels of
  its stations list the closest Citi Bike stations that have bikes, with an
  estimated walking time.
- When heavy rain or snow falls around that line too, both facts stand next to
  each other, with a note that we can't tell if they're connected. Heavy means
  7.6 mm of rain per hour, or 5 mm of melted snow (the threshold in WMO Guide No. 8).
- When a big event close to a station ends within an hour and a half, its panel
  says "Event ends around 10 PM nearby". Only when the source gives a real end
  time: a permit's hours also cover packing up. "Big" goes by the kind of event
  in its name (a festival, a parade, a 5K); there are no visitor numbers, so the
  site doesn't predict crowds.

To see it without waiting for a problem, open `/?dev&flag=G,L&sky=rain` and tap a
G or L station. The problem and the rain are then pretend.

**Buses.** Every 30 seconds the fetcher asks MTA Bus Time where every bus is
([`fetcher/buses.py`](nyc_pulse/fetcher/buses.py)); visitors' browsers never talk to MTA. Each bus is put on the path of its own
trip, from MTA's timetable.

- *Smooth and honest.* In between two positions a bus glides on at its own recent speed
  ([`busmotion.js`](nyc_pulse/web/static/map/busmotion.js)), but never backwards and never past its next stop. After two minutes
  without news it fades, after five it's gone.
- *Only what you see.* The map asks for the squares you're looking at. From far away there are no single buses, only the
  50 corridors as calm lines with a slow flow.
- *Tap a bus* for its destination, next stops and how old its position is; *tap a stop* for the next buses. Event panels and
  stations with problems list the nearest stops too.
- *Polite.* Arrival times are only fetched while someone uses the map. If MTA says no or asks us to slow down, we wait longer and
  longer, and the map says the buses aren't live.

**The 50 corridors.** In July 2026 the city and the MTA named 50 streets where buses should get 20% faster.
[`/corridors`](https://nycpulse.dev/corridors) lists them all; the map shows them under *CORRIDORS*.

- *A fair comparison.* Official speeds for August to November 2026 next to the same months in 2025, same routes, stretches,
  weekdays and hours, with the same weight per hour ([`buses/speeds.py`](nyc_pulse/buses/speeds.py)). Next to it stands the change
  on all other bus streets in the borough.
- *Speed now* is our own measurement from the live buses ([`buses/measure.py`](nyc_pulse/buses/measure.py)), always kept apart
  from the official numbers.
- *No claims.* We show a change, never a cause. With too little data there's no number.
- [How we measure this](https://nycpulse.dev/corridors/method) explains it in plain words, with the limits. The research and every
  test result are in [docs/BUSES.md](docs/BUSES.md).

![Buses at street level](docs/screens/buses-street.jpg)

<p>
<img src="docs/screens/corridors-view.jpg" alt="The 50 bus corridors on the map" width="49%">
<img src="docs/screens/corridor-32.jpg" alt="One corridor with its panel" width="49%">
</p>
<p>
<img src="docs/screens/corridors-page.jpg" alt="The page with all 50 corridors" width="49%">
<img src="docs/screens/corridor-32-chart.jpg" alt="A corridor's speed month by month" width="49%">
</p>
<img src="docs/screens/corridors-phone.jpg" alt="The corridors on a phone" width="98%">

**Data age.** The map says how old its data is ("radar 3 min ago"). When the
radar or the bike data is more than 15 minutes old it says so plainly and dims
it, instead of passing it off as live.

**Install as an app.** NYC Pulse has a web app manifest, its own icons
(drawn by `scripts/build_icons.py`) and a small service worker
([`web/service_worker/sw.js`](nyc_pulse/web/service_worker/sw.js)). The worker
keeps the app's own files so it opens quickly and shows a friendly page
without a connection. It never touches `/api/` or `/health`, so live data
always comes from the network, and a new deploy reaches users the next time
they open the app. On phones a small, dismissible hint mentions it once.

<p>
<img src="docs/screens/bikes-phone.jpg" alt="Citi Bike stations at street level on a phone" width="24%">
<img src="docs/screens/bike-station-phone.jpg" alt="A Citi Bike station panel on a phone" width="24%">
<img src="docs/screens/rain-phone.jpg" alt="Rain clouds on a phone" width="24%">
<img src="docs/screens/layers-phone.jpg" alt="The layers menu on a phone" width="24%">
</p>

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

Production settings are listed in [`.env.production.example`](.env.production.example).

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
                     weather.js, sky.js and clouds.js (the clouds), city.js and forest.js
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
- Bus data: [MTA Bus Time](https://bustime.mta.info/wiki/Developers/Index) and MTA's bus timetables. Bus speeds:
  [MTA Bus Route Segment Speeds](https://data.ny.gov/d/kufs-yh3x) on New York State's open data site; the summaries are ours.
  The corridors: ["Next Stop: Fast Buses, Better Service"](https://www.nyc.gov/html/brt/html/plan/plan.shtml) (NYC DOT and MTA,
  July 2026), drawn on the city's street centerline. Not affiliated with or endorsed by the MTA or the City.
- Bike data: Citi Bike system data (Lyft), used under its
  [Data Sharing Policy](https://citibikenyc.com/data-sharing-policy). Not affiliated.
  No Citi Bike or Lyft logos, colors or icons are used.
- Radar: [NOAA MRMS](https://www.nssl.noaa.gov/projects/mrms/) · Forecast:
  [National Weather Service](https://www.weather.gov/documentation/services-web-api).
  Not affiliated. US government data, in the public domain.
- Events: NYC Parks [public events](https://data.cityofnewyork.us/d/w3wp-dpdi) and
  [NYC Permitted Event Information](https://data.cityofnewyork.us/d/tvpp-9vvx), placed with
  Parks' [permit areas](https://data.cityofnewyork.us/d/c5vm-g2dk) and the city's
  [street centerline](https://data.cityofnewyork.us/d/inkn-q76z), all via NYC Open Data. Not affiliated.
- Buildings: [NYC Open Data](https://opendata.cityofnewyork.us/):
  [building footprints](https://data.cityofnewyork.us/d/5zhs-2jue) (OTI) and
  [PLUTO](https://data.cityofnewyork.us/d/64uk-42ks) (City Planning).
- Trees: NYC Parks' [forestry tree points](https://data.cityofnewyork.us/d/hn5i-inap)
  and the city's [2017 tree canopy](https://data.cityofnewyork.us/d/by9k-vhck), via NYC
  Open Data. The city and NYC Parks don't endorse this project.
- New Jersey's waterfront buildings: © OpenStreetMap contributors (Open
  Database License), via [Overpass](https://overpass-api.de/).
- Feeds are read with [nyct-gtfs](https://github.com/Andrew-Dickinson/nyct-gtfs) (MIT).
- Fonts: [Doto](https://github.com/oliverlalan/Doto) and
  [Nunito](https://github.com/googlefonts/nunito), both SIL Open Font License 1.1
  (see `nyc_pulse/web/static/fonts/OFL.txt` and `OFL-Nunito.txt`).
- Map data © [OpenStreetMap](https://www.openstreetmap.org/copyright)
  contributors; tiles by [OpenFreeMap](https://openfreemap.org) and
  [OpenMapTiles](https://openmaptiles.org). The map styles are our own.
- Map library: [MapLibre GL JS](https://maplibre.org) 6.23.0, BSD-3-Clause
  (see `nyc_pulse/web/static/vendor/maplibre-gl-6.23.0/LICENSE.txt`).
- Images are decoded with [Pillow](https://python-pillow.org) (MIT-CMU License).
- The app icons are our own, drawn in code by `scripts/build_icons.py`.
- Code: MIT License (see `LICENSE`).
