# NYC Pulse

A live dashboard of how New York moves right now: subway gaps, buses, Citi Bike, weather by neighborhood and tonight's events, styled as a retro LED departure board. This is a public portfolio project for Bram Smidt, who is applying for software internships in New York.

## How we work

- **Bram** owns the project and tests everything on his PC.
- **Claude (chat)** plans the work, writes the step prompts and reviews the code on GitHub.
- **Claude Code (you)** builds each step, runs it and tests it.
- Keep the code simple and readable, and explain each step in plain language. Prefer plain, well-named functions over clever tricks. Add a short comment wherever the *why* isn't obvious.
- At the end of every step, write a plain-language summary for Bram covering what you built, how the data flows, how to try it, and anything that went wrong or is still open.

## Environment

- Windows 11, PowerShell, Python 3 in a `venv/` folder.
- Give every command in PowerShell syntax.
- Work in small commits with clear messages, and push when a step is done and tested.

## Hard rules

- **Never commit secrets.** API keys live in `.env`, which is gitignored. Keep `.env.example` up to date with empty placeholders. Before every commit, check that no key, token or password is staged.
- **No MTA logos, official line bullets, maps or symbols.** They need a license. Use our own line badges: simple colored circles or squares with the letter or number in our own font.
- **No copied branding** from Citi Bike, Ticketmaster or anyone else. Show "data from ..." credits in plain text where a source's terms ask for it.
- **Fonts and assets** must carry an open license (for example the SIL Open Font License). Keep the license file in the repo.
- **Times:** store everything in UTC and display it in New York time (`America/New_York` via `zoneinfo`, plus the `tzdata` package on Windows). Bram is in Amsterdam, so never use the machine's local time for display or calculations.
- **Be polite to free APIs:** respect rate limits, use timeouts, and keep going calmly when a feed is down (log it and retry on the next cycle).
- Don't delete files outside this repo, and ask before deleting anything inside it that you didn't create in this step.

## Architecture

```
MTA feeds / buses / Citi Bike / weather / events
        |  (scheduled)
     fetcher   -> pulls each source on its own schedule, stores raw-ish rows, calculates train gaps;
        |          buses run on their own thread (fetcher/buses.py), which also measures our own corridor speeds
        |
     city build -> monthly job (nyc_pulse/city/, scripts/build-tiles.sh): NYC buildings and trees -> our own vector tiles,
        |          files in city-tiles/<version>/ served by Caddy at /tiles/ (data/tiles/ and Flask locally)
        |
     database  -> SQLite in development, PostgreSQL online (SQLAlchemy so the switch is one setting)
        |
     Flask API -> /api/lines, /api/lines/<line>/history, /api/stations/<id>/arrivals, /api/map/{lines,stations,trains},
                  /api/map/{buses/<x>/<y>,bus/<number>,bus-stops/...,corridors,corridor-speeds},
                  /api/bikes/{stations,status,stations/<id>}, /api/weather/now, /api/map/city, /api/events (map backend only), /health
        |
     website   -> "/" the 3D map (two worlds, mini trains, bikes, weather), "/board" the LED departure board, "/lines/<id>",
                  "/corridors" (all 50, "/corridors/<id>", "/corridors/method", "/corridors.csv"), "/about"; installable app (/manifest.webmanifest, /sw.js, /offline)
```

The fetcher and the website are separate processes. The website only reads from the database, so it never waits on an outside service. One exception: it writes a single
"the map was used" note (`web/map_used.py`), so the fetcher knows whether anyone needs bus arrival times.

## Data sources

| Layer | Source | Key | Schedule |
| --- | --- | --- | --- |
| Subway | MTA GTFS-realtime via the `nyct-gtfs` library (v2+, no key) | none | every 60 s |
| Subway service alerts | MTA GTFS-RT alerts, JSON version: `https://api-endpoint.mta.info/Dataservice/mtagtfsfeeds/camsys%2Fsubway-alerts.json` | none | every 2 min |
| Subway timetable ("normal" gaps, map shapes) | MTA static GTFS: `https://rrgtfsfeeds.s3.amazonaws.com/gtfs_subway.zip` (only the computed tables are kept: normal gaps and `map_layers`) | none | weekly |
| Base map | OpenFreeMap vector tiles `https://tiles.openfreemap.org/planet` (OpenStreetMap data; credit OpenFreeMap, OpenMapTiles, OpenStreetMap) | none | loaded by the visitor's browser |
| Buildings | NYC Open Data (Socrata, no key): footprints `5zhs-2jue` (outline, height, year) and PLUTO `64uk-42ks` (lot class, floors, historic district) | none | monthly |
| Trees | NYC Open Data: NYC Parks forestry tree points `hn5i-inap`; park woods from `city/data/park_canopy.bin` (made once from the 2017 LiDAR canopy, `by9k-vhck`) | none | monthly |
| New Jersey waterfront buildings | OpenStreetMap via Overpass (`overpass-api.de`, 2 requests per build; the last good download is the fallback) | none | monthly |
| Citi Bike | GBFS 2.3: `https://gbfs.citibikenyc.com/gbfs/2.3/gbfs.json` → `station_information` (hourly, ETag) and `station_status` (at the feed's ttl, 60 s) | none | every 60 s |
| Live buses | MTA Bus Time GTFS-RT `https://gtfsrt.prod.obanyc.com/{vehiclePositions,tripUpdates}` | `MTA_BUS_API_KEY` (fetcher only) | positions every 30 s; times every 60 s, only if the map was used in the last 10 min |
| Bus timetable | MTA static GTFS, six files (`buses/timetable.py`) | none | weekly |
| Official bus speeds | data.ny.gov `kufs-yh3x` (Socrata, no key) | none | a look once a day, a new month in 120 small requests |
| The 50 corridors | the plan "Next Stop: Fast Buses, Better Service" (July 2026) and the street centerline `inkn-q76z` | none | once, by `scripts/build_corridors.py` |
| Rain and snow | NOAA MRMS `https://mrms.ncep.noaa.gov/2D/{PrecipRate,PrecipFlag}/MRMS_*.latest.grib2.gz` (If-Modified-Since; PrecipFlag only when wet) | none | every 4 min |
| Weather chip | National Weather Service `api.weather.gov` `/points` (daily) → `forecastHourly` per borough (If-Modified-Since) | none (User-Agent required) | every 30 min |
| Events | NYC Open Data: NYC Parks public events `w3wp-dpdi`, Permitted Event Information `tvpp-9vvx` | none | every 6 h |
| Where permitted events are | NYC Open Data: Parks permit areas `c5vm-g2dk`, street centerline `inkn-q76z` (each place looked up once, then kept) | none | when a new place appears |
| Events (pending) | NYC Events Calendar API (`NYC_EVENTS_API_KEY`): needs a key from Bram and a look at its terms. Ticketmaster Discovery API (`TICKETMASTER_API_KEY`): access requested, waiting for an answer. Neither is built. | yes | - |

## Plan

- **Week 1:** live trains on screen (fetcher, database, a first LED-board page)
- **Week 2:** gap history, "worse than usual", service alerts, API, "today vs. normal" charts, PostgreSQL, Docker and CI (2a), then online (2b)
- **Week 3:** the map in two worlds, underground and street level, in 3D with mini trains (built: MapLibre GL JS 6.23.0 self-hosted in `static/vendor/`, our own styles in `static/map/styles/`, taste tests via `?dev` / `?look=`)
- **Week 4:** Citi Bike and weather by area, installable app (built)
- **Week 4.5:** the living city: our own buildings and trees, glossy water, weather, layers menu (built)
- **Week 5:** events in both worlds, the Tonight list, and how to get there (built); ticket source pending
- **Final stretch:** live buses and the 50 bus corridors (built), then deploy, README and demo. After that only fixes, no new layers.

## Style of the board

Orange or amber dot-matrix text on near-black, like a station departure board, for example `A · Far Rockaway · 3 min`. Use our own badge colors per line group. Keep it readable on a phone.

## The map (Week 3 notes)

- Map styles, fonts and icons are our own. Never use the MTA map's layout, colors or bullets; real geography only.
- The Content-Security-Policy for the map allows exactly one outside host (`tiles.openfreemap.org`, in `connect-src`) and `worker-src 'self'`; MapLibre's worker file gets the same policy. No `blob:`, no `data:`, no CDN. If MapLibre is updated, follow `static/vendor/maplibre-gl-*/SOURCE.md`.
- Map label fonts are prebuilt glyph files (`static/map/glyphs/`) made by `scripts/build_glyphs.py` (dev-only: Pillow, numpy, fontTools).
- Rising to street level lands above the place you were looking at, or in Manhattan if you hadn't moved the map yet (`landing.js`), at zoom 15.2 or closer (`STREET_LANDING_ZOOM`); with our own city tiles you can then zoom out to the whole city in 3D. (OpenFreeMap's own buildings, the fallback, only have heights from zoom 14.)

## Bikes, weather and the app (Week 4 notes)

- Citi Bike's Data Sharing Policy forbids re-hosting its data as a stand-alone dataset. `/api/bikes/*` is the map's backend only: no bulk or history export, not documented as a public API, and the history tables stay server-side. No Citi Bike or Lyft logos, brand colors or icons.
- Stations that aren't installed, renting and returning are "closed": grey, no glow, and never counted in area summaries.
- Data older than 15 minutes (`STALE_AFTER` in `thresholds.py`) is labelled as not live, never shown as current.
- Every outside request sends `config.USER_AGENT` (site + repo) and uses ETag / If-Modified-Since where the source supports it (`fetcher/polite.py`).
- The service worker (`web/service_worker/sw.js`) must never handle `/api/` or `/health` (tested in V8). Its cache name is a fingerprint of the static files; pages are never cached (CSP nonces). The app icons come from `scripts/build_icons.py`.

## The living city (Week 4.5 notes)

- **The tile build must never hurt the live site:** monthly at night New York time, `nice 19`, one core, its own 1.4 GB memory limit (don't raise it; process in smaller pieces instead), disk check first, build into a new version and switch only after `check()`. Keep one previous version (`--use VERSION` rolls back).
- Never process the 667 MB LiDAR file on the server. Filler trees are seeded by their grid cell, so they stand in the same place on every build and visit.
- Style numbers (`STYLES`) must match between `city/classify.py` and `static/map/city.js`.
- Tiles are immutable per version (cached for a year). To change what's in a tile, build a new version; never edit one.
- In MapLibre, zoom may only drive the outermost `interpolate`/`step`, and `within` doesn't work on polygons.
- No cloud shapes over the city: weather is soft shade plus rain and snow (`sky.js` decides, `skylayer.js` draws). The city stays readable in the heaviest rain, and light, moderate, heavy and violent must look different, mostly by how much falls and how fast. Light rain and snow barely tint the city: warm bricks and green parks stay (`fallLook`). It never catches a tap.
- Rain only where a live radar picture sees it. Everything is tied to places on the ground, so nothing jumps when the map moves. "Reduce motion" = still.
- The layers menu stores what's switched OFF (`nycpulse.layers-off`), so a new layer starts on for everyone. Add its switch in `map.html` and its id in `layers.js`.
- Dev switches: `?dev&sky=rain|snow|cloudy|clear`, `?look=...` (see `docs/MAP.md`).

## Events (Week 5 notes)

- A source is one module in `nyc_pulse/events/` with `NAME`, `CREDIT` and `fetch(get_json, now)`, added to `SOURCES` in `fetcher/events.py`. **Never use SeatGeek**: its terms forbid systematically storing its data. No scraping.
- Permits are mostly routine sports bookings, and some name private people or sensitive gatherings. The filter in `events/permits.py` leaves those out; when in doubt, leave it out.
- **Never guess a pin.** `events/places.py` returns nothing unless the permit's words match an official park area or street block. Such an event is listed without a pin.
- Event text and links are untrusted: `textContent` only, links only through `events/links.py` (https, official domains). A new source's domains are added there on purpose, one by one.
- No descriptions, photos, contact names or phone numbers are stored.
- "Free" only when the source says so. Permit hours may include setting up, and the panel says that.
- "Big" (`is_big` in `web/events_api.py`) goes by the kind of event in its name. We have no visitor numbers, so never show or predict crowds.
- The visitor's location is asked only after a tap on "Nearby", lives in a variable in `events.js`, and is never sent or stored. Only the map page may ask (`Permissions-Policy`).
- Logs go through `redact.py`, so a key can't end up in them.

## Connections (end of week 5)

- The rules live in `static/map/connections.js` (pure, tested in `tests/test_connections.py`); `app.js` only draws them in the station and line panels.
- Two facts next to each other, **never a cause**: a line's problem and heavy weather are shown side by side with a note saying we can't tell if they're connected.
- Heavy means 7.6 mm/h of rain, or 5 mm/h of melted water for snow (WMO Guide No. 8, volume I, chapter 14), and only from a radar picture that's still live.
- "Event ends around ..." needs a big event with a real end time. A permit's end also covers packing up, so it never counts.
- In the middle zoom, normal bike stations are small dots on purpose, so events win. Keep empty and full ones prominent.
- Try it: `?dev&flag=G,L&sky=rain`, then tap a G or L station.

## Buses and corridors (final stretch notes)

- **The bus key travels in the web address**, so errors from MTA requests never carry the address (`FeedError`, `raise ... from None`) and
  only the fetcher gets the key. Tests check that it can't appear in logs, errors or answers.
- MTA's terms: visitors get the data from our server, never MTA's; say how old it is as soon as it's more than a minute behind; never call it
  accurate, complete or timely; don't suggest MTA licensed the site.
- If MTA refuses or slows us down, `Backoff` waits longer and longer. Never add a faster retry.
- A drawn bus never goes backwards and never past its next stop. It fades after 2 minutes without news and is gone after 5.
- Ids of bus paths are never used twice, so an old path can't be mistaken for a new one.
- The timetable's timing points (nobody can get on or off) stay in a path for the speeds, but are never shown as a stop. If
  `read_timetable` keeps something new, raise `READING` in `fetcher/buses.py`, or servers wait for MTA's next timetable.
- "Finished" always names what the city finished (`finished_text`): on Flatbush Av that's only the northern part.
- **Official speeds and our own measurement never meet**: no shared chart line, no average, no comparison. Ours is only "speed now".
- Neutral words: no praise, no blame, never a cause. The CSV and the pages take their words from `web/corridor_data.py`.
- "Too early to tell" instead of a number when the rules in `buses/speeds.py` say so. "Faster" or "slower" needs 2% and every month agreeing.
- Say a project is finished only with a link to the city saying so (`FINISHED` in `scripts/build_corridors.py`).
- Ends read from the map are labelled "ends read from the map, approximate" everywhere.
- Numbers, tests and doubts live in `docs/BUSES.md`. Rebuild: `scripts/build_corridors.py`, then `scripts/build_corridor_speeds.py`.
- On the map: far away 50 calm lines, from zoom 13.3 real buses, from 15.4 their stops. The Corridors view hides trains, bikes and weather.
- Links: `/?corridors=all` and `/?corridor=39`.

## Quality bar

- `pytest` tests for parsing and calculations, using saved sample feed files in `tests/fixtures/` so the tests run offline.
- Run the tests before every push.
- Keep `requirements.txt` current.
- Keep `README.md` short: about one screen, with a link to how to run it locally (`docs/DEVELOPMENT.md`). "How I made this" and
  "What I learned" are Bram's own words: never change them or add claims about Bram. Everything longer goes in `docs/` (`TOUR`, `HOW-IT-WORKS`,
  `MAP`, `API`, `DEVELOPMENT`, `CREDITS`, `BUSES`, `DEPLOY`, `DEMO`, `OPEN`). Keep `docs/OPEN.md` true.
- Link previews (`_sharing.html`, `static/share.jpg`) come from `scripts/build_share_image.py`; rerun it after a big change in the map's look.
