# NYC Pulse

A live dashboard of how New York moves right now, styled as a retro amber LED
departure board. Week 1 shows the subway: how many trains are running on
every line, and the next trains at any station you pick, in New York time.
Citi Bike, weather and events follow in later weeks.

```
MTA feeds --(every 60 s)--> fetcher --> database --> Flask website (reloads every 30 s)
```

The **fetcher** and the **website** are two separate programs. The fetcher
downloads the 8 MTA subway feeds every minute and stores what it finds. The
website only reads from the database, so a slow MTA feed never makes the page
slow.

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

Open <http://127.0.0.1:5000> in your browser. The fetcher prints one line per
minute, for example:

```
09:05:59 NY | 8/8 feeds ok | 483 trips | 9770 arrivals | 0 delay alerts | 5.6s
```

Use `python -m nyc_pulse.fetcher --once` to run a single cycle and stop.
If a feed is down, the fetcher logs it, records a failed run and tries again
next minute. On the board, lines whose data is older than 3 minutes show
`NO DATA`.

## Tests

```powershell
python -m pytest
```

The tests run offline on real MTA feeds saved in `tests/fixtures/`.

## Project layout

```
nyc_pulse/
  config.py        settings from .env, New York time zone
  lines.py         every line, its MTA feed and our own badge colors
  db.py            SQLAlchemy tables: fetch_runs, trips, stop_arrivals, alerts
  fetcher/
    parse.py       feed bytes -> trips, arrivals, alerts (no network, no database)
    store.py       upsert the parsed feed into the database
    run.py         the 60-second loop
  web/
    __init__.py    Flask app and the board page
    queries.py     what the board reads from the database
    templates/     board.html
    static/        board.css and the Doto font
tests/             pytest tests and saved feeds
```

## How times work

All times are stored in UTC and shown in New York time
(`America/New_York` via `zoneinfo`, with the `tzdata` package on Windows).
The `nyct-gtfs` library converts feed times to the computer's own time zone,
so the parser reads the raw UTC timestamps instead.

## Credits and licenses

- Subway data from the MTA (GTFS-realtime feeds). This project is not
  affiliated with or endorsed by the MTA. Line badges and colors are our own.
- Feeds are read with [nyct-gtfs](https://github.com/Andrew-Dickinson/nyct-gtfs) (MIT).
- Font: [Doto](https://github.com/oliverlalan/Doto), SIL Open Font License 1.1
  (see `nyc_pulse/web/static/fonts/OFL.txt`).
- Code: MIT License (see `LICENSE`).
