# NYC Pulse

### [nycpulse.dev](https://nycpulse.dev): New York, moving, right now

A live 3D map of the city, with moving subway trains and buses, Citi Bike, the weather and tonight's events.

[![One city, two worlds: the subway as a glowing LED board, and the streets above it](docs/screens/two-worlds.jpg)](https://nycpulse.dev)

**Three things that make it special**

1. **Two worlds, one button.** Underground, the subway is a giant amber LED board. Street level is a bright toy city with every
   building at its real height. Mini trains and buses glide along their real routes.
2. **Honest numbers.** Are buses getting faster on the [50 streets](https://nycpulse.dev/corridors) where the city wants 20%? The site
   compares the same months, days and hours, and says "too early to tell" when there's too little data. Estimates and old data are labelled.
3. **Built to run for real.** It's a public service with tests, backups, security checks and a careful pace for every free data source.

**Tech:** Python, Flask, PostgreSQL, MapLibre GL with our own WebGL layers, Docker and Caddy on one small server, GitHub Actions.

## Read more

| | |
| --- | --- |
| [A tour](docs/TOUR.md) | Everything the site does, in pictures |
| [How it works](docs/HOW-IT-WORKS.md) | From the feeds to the screen, and how a "gap" is measured |
| [The map](docs/MAP.md) | Every layer, how heavy it is, and the style switches |
| [Buses and the 50 corridors](docs/BUSES.md) | The research, the method, the accuracy tests and the doubts |
| [Run it yourself](docs/DEVELOPMENT.md) | Setup, settings, database, tests, project layout |
| [The API](docs/API.md) | What's public and what the answers look like |
| [Going online](docs/DEPLOY.md) and [security](SECURITY.md) | The runbook of the live server, and how it's protected |
| [What's still open](docs/OPEN.md) | Known limits, and what we're waiting for |

## Try it on your own computer

You need Python 3.11 or newer. In PowerShell, from the project folder:

```powershell
python -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
Copy-Item .env.example .env
python -m nyc_pulse.fetcher
```

Then, in a second window: `.\venv\Scripts\Activate.ps1` and `python -m nyc_pulse.web`, and open <http://localhost:5000>.
The buses need a free MTA key, the rest works without. [The details](docs/DEVELOPMENT.md).

## Credits

Live data from the MTA, Citi Bike, NOAA, the National Weather Service, NYC Open Data and NYC Parks; map data ©
[OpenStreetMap](https://www.openstreetmap.org/copyright) contributors via OpenFreeMap and OpenMapTiles. None of them made, endorse or
are affiliated with this site. All badges, colors and icons are our own. [Every source and license](docs/CREDITS.md). Code: MIT License.
