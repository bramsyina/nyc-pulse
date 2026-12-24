# A tour of NYC Pulse

Everything the site can do, with screenshots.

[Back to the README](../README.md)

**Live: [nycpulse.dev](https://nycpulse.dev)**

A live dashboard of how New York moves right now. The homepage is a tilted 3D
map of the city in two worlds, with every subway train moving on it:

- **Underground**: the network as a giant amber LED board, glowing dot-trail
  lines in our own colors, stations as rings, dim building outlines.
- **Street level**: a bright, glassy "Frutiger Aero" New York with white and
  teal towers, brick blocks and brownstone rows. Every building in the city
  stands there with its real outline and height, every street tree where it
  really grows, the water shimmers, and soft shadows drift over the city with
  the real wind. Rain and snow fall only where the radar sees them. Plus every Citi Bike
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

![Underground](screens/underground-desktop.jpg)
![The whole city, calm from afar](screens/city-calm.jpg)
![Manhattan and Brooklyn at street level, in real light rain](screens/city.jpg)
![Tonight at street level](screens/events-street.jpg)
![Rain over Manhattan (simulated)](screens/rain.jpg)
<sub>The rain in this last picture is simulated, from light at its edges to violent in the middle.</sub>

<p>
<img src="screens/brownstones.jpg" alt="A brownstone street in Brooklyn" width="49%">
<img src="screens/midtown.jpg" alt="Midtown" width="49%">
<img src="screens/central-park.jpg" alt="Central Park" width="49%">
</p>

The departure board lives at [`/board`](https://nycpulse.dev/board):

- the next trains at any station, in New York time
- every line: trains running, how far apart they are versus normal, and a
  **SLOW** flag when gaps are 1.5x normal or worse
- a **NO TRAINS 22 MIN** flag when a line is suspended or stuck
- MTA service alerts (planned work, suspensions, delays)
- a page per line with a "today vs normal" chart
- a JSON API and a `/health` check for uptime monitoring

It's built to run as a real public service: see [SECURITY.md](../SECURITY.md) for how it's protected and
[docs/DEPLOY.md](DEPLOY.md) for how it goes online.
