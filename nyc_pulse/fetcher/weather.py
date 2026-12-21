"""Weather by area: rain and snow from radar, and the next hours from the forecast.

Two free US government sources (public data, no key; we credit them and don't
imply they endorse us):

    NOAA MRMS radar     where it's raining or snowing right now, at about 1 km,
                        updated every 2 minutes. We read it every 4 minutes.
    National Weather    the hourly forecast for 6 points around the city,
    Service (NWS)       read every 30 minutes, only downloaded if it changed.

Both are stored in source_data as small JSON documents, ready for the API.
"""

import json
import logging
import re
from datetime import datetime, timedelta

from sqlalchemy.orm import Session

from nyc_pulse.fetcher.grib import read_grid
from nyc_pulse.fetcher.polite import get_if_changed, source

MRMS = "https://mrms.ncep.noaa.gov/2D/{product}/MRMS_{product}.latest.grib2.gz"
NWS_POINT = "https://api.weather.gov/points/{lat},{lon}"
GEOJSON = "application/geo+json"

log = logging.getLogger(__name__)

WET_MM_PER_HOUR = 0.1  # less than this counts as dry
FORECAST_HOURS_KEPT = 24  # the API shows the next 12; keep extra for a late update

# One forecast point per borough, plus Jersey City for the stations across the river.
# (slug, name, lat, lon): the forecast is for that point (NWS's 2.5 km grid).
AREAS = [
    ("manhattan", "Manhattan", 40.7831, -73.9712),
    ("brooklyn", "Brooklyn", 40.6782, -73.9442),
    ("queens", "Queens", 40.7282, -73.7949),
    ("bronx", "The Bronx", 40.8448, -73.8648),
    ("staten-island", "Staten Island", 40.5795, -74.1502),
    ("jersey-city", "Jersey City", 40.7178, -74.0431),
]

# Extra points that help the map pick the right area for where it's looking
# (e.g. Lower Manhattan is closer to Jersey City's point than to Central Park's).
AREA_CENTERS = {
    "manhattan": [(40.7075, -74.0113), (40.7484, -73.9857), (40.8448, -73.9400)],
    "brooklyn": [(40.6928, -73.9903), (40.7081, -73.9571), (40.6100, -73.9600)],
    "queens": [(40.7447, -73.9485), (40.7600, -73.8300), (40.6650, -73.8000)],
    "bronx": [(40.8200, -73.9100), (40.8700, -73.8300)],
    "staten-island": [],
    "jersey-city": [(40.7440, -74.0324), (40.7280, -74.0780)],
}


# --- radar ----------------------------------------------------------------------------------


def precipitation_kind(flag: float) -> str:
    """MRMS's precipitation type flag -> what we draw."""
    flag = round(flag)
    if flag == 3:
        return "snow"
    if flag in (6, 96):
        return "storm"
    if flag == 7:
        return "hail"
    return "rain"  # warm/cool/tropical stratiform rain, or unknown


def intensity(rate: float) -> str:
    """mm per hour -> the usual meteorological words."""
    if rate < 2.5:
        return "light"
    if rate < 7.6:
        return "moderate"
    if rate < 50:
        return "heavy"
    return "violent"


def wet_cells(rate_grid, flag_grid=None) -> tuple[list[list], float]:
    """[lon, lat, mm/h, kind] for every wet cell (cell centers), and the share
    of cells the radar covers at all (-3 means "no radar here")."""
    cells, covered, total = [], 0, 0
    for row, values in enumerate(rate_grid.values):
        for col, rate in enumerate(values):
            total += 1
            if rate < 0:
                continue
            covered += 1
            if rate < WET_MM_PER_HOUR:
                continue
            flag = flag_grid.values[row][col] if flag_grid and row < len(flag_grid.values) else 0
            cells.append([
                round(rate_grid.west + col * rate_grid.step, 3),
                round(rate_grid.north - row * rate_grid.step, 3),
                round(rate, 1),
                precipitation_kind(flag),
            ])
    return cells, (covered / total if total else 0.0)


def fetch_radar(session: Session, now: datetime, download=get_if_changed) -> str | None:
    """Every 4 minutes: the latest rain rate, and the rain/snow type only when it's wet."""
    state = source(session, "radar")
    rate_file = download(MRMS.format(product="PrecipRate"), state, now, accept="application/octet-stream")
    if not rate_file.changed:
        session.commit()
        return None
    rate_grid = read_grid(rate_file.content)
    cells, coverage = wet_cells(rate_grid)
    if cells:  # only then do we need to know what's falling
        flag_file = download(MRMS.format(product="PrecipFlag"), source(session, "radar_flag"), now,
                             accept="application/octet-stream")
        if flag_file.changed:
            cells, coverage = wet_cells(rate_grid, read_grid(flag_file.content))
    state.data_time = rate_grid.time
    state.body = json.dumps({"step": rate_grid.step, "coverage": round(coverage, 3), "cells": cells},
                            separators=(",", ":"))
    session.commit()
    return f"radar {len(cells)} wet cells" if cells else "radar dry"


# --- forecast -------------------------------------------------------------------------------


def condition(short_forecast: str) -> str:
    """NWS's words ("Chance Light Rain", "Mostly Sunny") -> one of our own icons."""
    text = short_forecast.lower()
    for words, kind in (
        (("thunder", "t-storm"), "storm"),
        (("snow", "flurries", "sleet", "freezing", "ice", "wintry"), "snow"),
        (("rain", "showers", "drizzle"), "rain"),
        (("fog", "haze", "smoke", "mist"), "fog"),
        (("mostly cloudy", "overcast"), "cloudy"),
        (("partly", "mostly sunny", "mostly clear"), "partly"),
        (("cloudy",), "cloudy"),
        (("sunny", "clear", "fair"), "clear"),
        (("wind", "breezy", "blustery"), "wind"),
    ):
        if any(word in text for word in words):
            return kind
    return "cloudy"


def _mph(wind_speed: str | None) -> int | None:
    """"5 to 10 mph" -> 10."""
    numbers = [int(n) for n in re.findall(r"\d+", wind_speed or "")]
    return max(numbers) if numbers else None


COMPASS = ["N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE", "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW"]


def _degrees(direction: str | None) -> int | None:
    """"NW" -> 315: where the wind comes from, in degrees (the map's clouds drift the other way)."""
    direction = (direction or "").strip().upper()
    return COMPASS.index(direction) * 45 // 2 if direction in COMPASS else None


def parse_hourly_forecast(data: dict, now: datetime) -> list[dict]:
    """The hours from now on, in our own small format (times in UTC seconds)."""
    hours = []
    for period in data.get("properties", {}).get("periods", []):
        try:
            start = datetime.fromisoformat(period["startTime"])
            end = datetime.fromisoformat(period["endTime"])
            temperature = int(period["temperature"])
        except (KeyError, TypeError, ValueError):
            continue
        if end <= now:
            continue
        if period.get("temperatureUnit") == "C":
            temperature = round(temperature * 9 / 5 + 32)
        text = str(period.get("shortForecast") or "")[:80]
        hours.append({
            "start": round(start.timestamp()),
            "end": round(end.timestamp()),
            "temp_f": temperature,
            "rain_chance": (period.get("probabilityOfPrecipitation") or {}).get("value") or 0,
            "condition": condition(text),
            "text": text,
            "day": bool(period.get("isDaytime")),
            "wind_mph": _mph(period.get("windSpeed")),
            "wind_from": _degrees(period.get("windDirection")),
        })
        if len(hours) == FORECAST_HOURS_KEPT:
            break
    return hours


def _forecast_url(session: Session, slug: str, lat: float, lon: float, now: datetime, download) -> str:
    """NWS first maps a point to its forecast grid; that rarely changes, so once a day."""
    state = source(session, f"nws_point:{slug}")
    if state.body is None or state.fetched_at is None or now - state.fetched_at > timedelta(days=1):
        found = download(NWS_POINT.format(lat=lat, lon=lon), state, now, accept=GEOJSON)
        if found.changed:
            state.body = json.loads(found.content)["properties"]["forecastHourly"]
    return state.body


def fetch_forecasts(session: Session, now: datetime, download=get_if_changed) -> str | None:
    """Every 30 minutes: each area's hourly forecast. One area failing doesn't
    stop the others; it keeps its last forecast and tries again next time."""
    updated, failed = 0, []
    for slug, name, lat, lon in AREAS:
        try:
            url = _forecast_url(session, slug, lat, lon, now, download)
            state = source(session, f"forecast:{slug}")
            found = download(url, state, now, accept=GEOJSON)
            if found.changed:
                data = json.loads(found.content)
                state.body = json.dumps(parse_hourly_forecast(data, now), separators=(",", ":"))
                generated = data.get("properties", {}).get("updateTime")
                state.data_time = datetime.fromisoformat(generated) if generated else now
                updated += 1
            session.commit()
        except Exception as error:  # noqa: BLE001 - log it, keep the other areas going
            session.rollback()
            log.warning("forecast for %s failed: %s: %s", name, type(error).__name__, error)
            failed.append(f"{name}: {type(error).__name__}")
    if failed:
        return f"forecast {updated} updated, failed: {', '.join(failed)}"
    return f"forecast {updated} updated" if updated else None
