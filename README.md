# NYC Pulse

**[nycpulse.dev](https://nycpulse.dev)**: a live 3D map of New York, with moving subway trains and buses, Citi Bike, the weather and tonight's events.

[![One city, two worlds: the subway as a glowing LED board, and the streets above it](docs/screens/two-worlds.jpg)](https://nycpulse.dev)

- **Two worlds, one button.** Underground, the subway is a giant LED board. Street level is a bright 3D city with real building heights.
- **Honest numbers.** Are buses getting faster on the [50 streets](https://nycpulse.dev/corridors) where the city wants 20%? Same months, days and hours, before and after.
- **Built to run for real.** Tests, nightly backups, security checks, and a careful pace for every free data source.

**Tech:** Python, Flask, PostgreSQL, MapLibre GL with our own WebGL layers, Docker, Caddy, GitHub Actions.

## How I made this

I built NYC Pulse with AI tools, and I'm open about that. The idea and the decisions are mine: what it shows, how it should feel, and what it must never claim. I planned each step with Claude, Claude Code wrote the code, and I tested it on my own phone, found bugs and sent them back. I set up the domain, the server access and the keys myself.

## What I learned

- Two things happening at the same time doesn't mean one caused the other. That's why the site never says a street got faster because of a project.
- "I don't know" is a real answer. Of the 50 corridors, 5 are too early to tell and 7 have no official speed data, and the site says so.
- Keys and passwords don't belong in code. They stay on the server, and never in GitHub or a chat.

## More

[A tour in pictures](docs/TOUR.md) · [How it works](docs/HOW-IT-WORKS.md) · [The map](docs/MAP.md) · [Buses and corridors](docs/BUSES.md) · [Run it on your own computer](docs/DEVELOPMENT.md) · [API](docs/API.md) · [Going online](docs/DEPLOY.md) · [Security](SECURITY.md) · [What's still open](docs/OPEN.md)

<sub>Data from the MTA, Citi Bike, NOAA, the National Weather Service, NYC Open Data and NYC Parks; map data © [OpenStreetMap](https://www.openstreetmap.org/copyright) contributors. Not affiliated with or endorsed by any of them. [All credits and licenses](docs/CREDITS.md). Code: MIT License.</sub>
