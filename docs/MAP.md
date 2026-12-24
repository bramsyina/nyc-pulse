# The map

How each layer of the map works, what it weighs, and the style switches.

[Back to the README](../README.md)

## The map

**Mini trains.** The MTA feed says when each train should reach its next
stops, not where it is. For every live train the server works out the station
it last passed, the next one, and when it left and arrives
([`web/trains.py`](../nyc_pulse/web/trains.py)). The browser then slides a small
train along the real track between those two stations, 60 times a second, and
corrects it every 20 seconds by gliding (never jumping) to the new estimate.
The positions are estimates, and the map says so.

**Track shapes.** Once a week the fetcher downloads the MTA timetable anyway.
From it, [`fetcher/map_data.py`](../nyc_pulse/fetcher/map_data.py) cuts every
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
[`nyc_pulse/city/build.py`](../nyc_pulse/city/build.py): once a month it downloads
the city's building outlines and heights, each lot's age and type (PLUTO) and
every tree NYC Parks looks after, and cuts them into small files, one per map
square and zoom level.

- *Color by era and type* ([`classify.py`](../nyc_pulse/city/classify.py)):
  brownstones, pre-war brick, cast-iron SoHo, limestone towers, teal glass,
  small homes, factories, civic buildings. It's a best guess from the year,
  the floors, the lot's class and the historic district.
- *Level of detail.* Zoomed out (10-13) buildings of a block that look alike
  melt into simple shapes; from zoom 14 it's every real outline. A tilted
  view mixes them: real buildings nearby, simple shapes towards the horizon.
- *Trees.* A soft green canopy from afar, from zoom 15 small glossy trees drawn
  by [`forest.js`](../nyc_pulse/web/static/map/forest.js). Trees deep in the parks
  aren't recorded one by one, so there we plant filler trees where the city's
  2017 laser scan saw woods. Those spots are a 202 KB file in the repo
  (`nyc_pulse/city/data/park_canopy.bin`, made once by
  `scripts/build_park_canopy.py`), so they never move.
- *New Jersey's* waterfront isn't in the city's data; those buildings come from
  OpenStreetMap, in a plain style.

Without our tiles (a fresh checkout) the map simply shows OpenFreeMap's
buildings. To build them on your PC, see [Build the city](DEVELOPMENT.md#build-the-city-optional).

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
| Weather | `shadows` (default), `wisps` (plus thin clouds near the edges), `mist` (plus a light haze over the rain) | `/?look=wisps` |
| Event markers | `balloons` (default), `tickets`, `beams` | `/?look=tickets` |

Combine them with commas: `/?look=ghost,soft,lagoon,pins,mist`. With `?dev`,
`&flag=G,L` also pretends the G and L have problems, and `&sky=rain`, `snow`,
`cloudy` or `clear` pretends that weather.

**Citi Bike.** Every minute (the feed's own pace) the fetcher reads Citi Bike's
public GBFS feed ([`fetcher/bikes.py`](../nyc_pulse/fetcher/bikes.py)): bikes,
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
itself in [`fetcher/grib.py`](../nyc_pulse/fetcher/grib.py)) and cuts out New York.
There are no cloud shapes on the map, only what weather does to the city
([`sky.js`](../nyc_pulse/web/static/map/sky.js) decides what goes where,
[`skylayer.js`](../nyc_pulse/web/static/map/skylayer.js) draws it):

- *Shadows* are the shade of clouds you don't see. How much of the city they cover follows the
  forecast's words ("Mostly Sunny"), and they drift with its wind, six times faster than in real
  life so you can see it. A clear sky has none.
- *Rain* falls only over the wet cells. The city gets a little darker and cooler there, and the harder
  it falls, the more, faster and longer the thin streaks. The cells are smoothed, so you never see squares.
- *Snow* is small white flakes over a slightly lighter city.
- Everything is tied to places on the ground, so it moves along when you move the map. It never catches
  a tap, and it stands still when your device asks for less motion.

Drawing it takes about 0.2 milliseconds per frame on that desktop in (simulated) heavy rain, and 0.1 at
phone size on GFX Low.

A chip in the corner shows the conditions and the next hours from the National Weather
Service for the borough you're looking at; underground it shrinks to a small
"above ground" chip.

**Events.** Four times a day the fetcher reads two city lists: NYC Parks' public
events and the city's event permits ([`nyc_pulse/events/`](../nyc_pulse/events)).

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
<img src="screens/event-panel.jpg" alt="An event with its nearest trains, bikes and weather" width="49%">
<img src="screens/events-underground.jpg" alt="Event signs at the stations underground" width="49%">
<img src="screens/tonight-phone.jpg" alt="The Tonight list on a phone" width="24%">
</p>

**Connections.** The layers know a little about each other. The rules are small,
tested functions in [`static/map/connections.js`](../nyc_pulse/web/static/map/connections.js):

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
([`fetcher/buses.py`](../nyc_pulse/fetcher/buses.py)); visitors' browsers never talk to MTA. Each bus is put on the path of its own
trip, from MTA's timetable.

- *Smooth and honest.* In between two positions a bus glides on at its own recent speed
  ([`busmotion.js`](../nyc_pulse/web/static/map/busmotion.js)), but never backwards and never past its next stop. After two minutes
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
  weekdays and hours, with the same weight per hour ([`buses/speeds.py`](../nyc_pulse/buses/speeds.py)). Next to it stands the change
  on all other bus streets in the borough.
- *Speed now* is our own measurement from the live buses ([`buses/measure.py`](../nyc_pulse/buses/measure.py)), always kept apart
  from the official numbers.
- *No claims.* We show a change, never a cause. With too little data there's no number.
- [How we measure this](https://nycpulse.dev/corridors/method) explains it in plain words, with the limits. The research and every
  test result are in [docs/BUSES.md](BUSES.md).

![Buses at street level](screens/buses-street.jpg)

<p>
<img src="screens/corridors-view.jpg" alt="The 50 bus corridors on the map" width="49%">
<img src="screens/corridor-32.jpg" alt="One corridor with its panel" width="49%">
</p>
<p>
<img src="screens/corridors-page.jpg" alt="The page with all 50 corridors" width="49%">
<img src="screens/corridor-32-chart.jpg" alt="A corridor's speed month by month" width="49%">
</p>
<img src="screens/corridors-phone.jpg" alt="The corridors on a phone" width="98%">

**Data age.** The map says how old its data is ("radar 3 min ago"). When the
radar or the bike data is more than 15 minutes old it says so plainly and dims
it, instead of passing it off as live.

**Install as an app.** NYC Pulse has a web app manifest, its own icons
(drawn by `scripts/build_icons.py`) and a small service worker
([`web/service_worker/sw.js`](../nyc_pulse/web/service_worker/sw.js)). The worker
keeps the app's own files so it opens quickly and shows a friendly page
without a connection. It never touches `/api/` or `/health`, so live data
always comes from the network, and a new deploy reaches users the next time
they open the app. On phones a small, dismissible hint mentions it once.

<p>
<img src="screens/bikes-phone.jpg" alt="Citi Bike stations at street level on a phone" width="24%">
<img src="screens/bike-station-phone.jpg" alt="A Citi Bike station panel on a phone" width="24%">
<img src="screens/rain-phone.jpg" alt="Simulated rain on a phone" width="24%">
<img src="screens/layers-phone.jpg" alt="The layers menu on a phone" width="24%">
</p>
<sub>The rain in the third picture is simulated.</sub>

<p>
<img src="screens/underground-station.jpg" alt="Underground with a station board" width="49%">
<img src="screens/street-phone.jpg" alt="Street level on a phone" width="24%">
<img src="screens/underground-phone.jpg" alt="Underground on a phone" width="24%">
</p>
