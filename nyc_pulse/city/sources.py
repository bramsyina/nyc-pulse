"""Download the city's open data for the tile build, politely.

All four datasets come from NYC Open Data (Socrata), page by page:

    Building Footprints   5zhs-2jue  city tech office (OTI), ~1.1 million buildings
    PLUTO                 64uk-42ks  City Planning (DCP), ~860,000 tax lots
    Forestry Tree Points  hn5i-inap  NYC Parks, ~900,000 standing trees
    Parks Properties      enfh-gkve  NYC Parks, ~2,000 park outlines

Across the Hudson, NYC's data stops. The New Jersey waterfront (Jersey City,
Hoboken, Weehawken up to Fort Lee) comes from OpenStreetMap through the
Overpass API, the same data OpenFreeMap's map is made from: one request per
half of the waterfront, once a month.

Each page is 50,000 rows, with our User-Agent, a timeout, a short pause
between pages and a few calm retries. Rows are handed on one page at a time,
so the whole city never has to sit in memory as JSON.
"""

import logging
import time
from collections.abc import Iterator

import requests

from nyc_pulse.config import USER_AGENT

log = logging.getLogger(__name__)

BASE = "https://data.cityofnewyork.us/resource"
PAGE = 50_000
PAUSE_SECONDS = 1.0
RETRIES = 4

FOOTPRINTS = "5zhs-2jue"
PLUTO = "64uk-42ks"
TREES = "hn5i-inap"
PARKS = "enfh-gkve"


def _get(session: requests.Session, url: str, params: dict) -> requests.Response:
    for attempt in range(1, RETRIES + 1):
        try:
            response = session.get(url, params=params, timeout=180)
            if response.status_code in (429, 500, 502, 503, 504):
                raise requests.HTTPError(f"HTTP {response.status_code}")
            response.raise_for_status()
            return response
        except (requests.ConnectionError, requests.Timeout, requests.HTTPError) as error:
            if attempt == RETRIES:
                raise
            wait = 10 * attempt
            log.warning("%s failed (%s), trying again in %d s", url, error, wait)
            time.sleep(wait)
    raise AssertionError("unreachable")


def rows(dataset: str, select: str, where: str | None = None, geojson: bool = False,
         session: requests.Session | None = None) -> Iterator[list]:
    """Yield one page (a list of rows, or GeoJSON features) at a time."""
    session = session or requests.Session()
    session.headers["User-Agent"] = USER_AGENT
    url = f"{BASE}/{dataset}.{'geojson' if geojson else 'json'}"
    offset = 0
    while True:
        params = {"$select": select, "$order": ":id", "$limit": PAGE, "$offset": offset}
        if where:
            params["$where"] = where
        data = _get(session, url, params).json()
        page = data["features"] if geojson else data
        if not page:
            return
        yield page
        offset += len(page)
        if len(page) < PAGE:
            return
        time.sleep(PAUSE_SECONDS)


OVERPASS = "https://overpass-api.de/api/interpreter"
# The New Jersey side, as (lon, lat): along the middle of the Hudson, the
# Upper Bay and the Kill van Kull, so nothing in New York City is inside.
NJ_WATERFRONT = [
    (-74.120, 40.647), (-74.055, 40.649), (-74.052, 40.690), (-74.027, 40.708), (-74.024, 40.722),
    (-74.018, 40.745), (-74.008, 40.770), (-73.980, 40.800), (-73.955, 40.850), (-73.934, 40.880),
    (-73.925, 40.900), (-74.120, 40.900),
]
NJ_SPLIT_LAT = 40.745  # two requests, south and north of Hoboken


def _overpass_query(south: bool) -> str:
    poly = " ".join(f"{lat} {lon}" for lon, lat in NJ_WATERFRONT)
    box = f"40.6,-74.2,{NJ_SPLIT_LAT},-73.9" if south else f"{NJ_SPLIT_LAT},-74.2,40.95,-73.9"
    return f'[out:json][timeout:300];way["building"](poly:"{poly}")({box});out tags geom;'


def nj_buildings(session: requests.Session | None = None) -> Iterator[list]:
    """OpenStreetMap buildings on the New Jersey waterfront, in two parts."""
    session = session or requests.Session()
    session.headers["User-Agent"] = USER_AGENT
    for south in (True, False):
        for attempt in range(1, RETRIES + 1):
            try:
                response = session.post(OVERPASS, data={"data": _overpass_query(south)}, timeout=360)
                if response.status_code in (429, 502, 503, 504):
                    raise requests.HTTPError(f"HTTP {response.status_code}")
                response.raise_for_status()
                break
            except (requests.ConnectionError, requests.Timeout, requests.HTTPError) as error:
                if attempt == RETRIES:
                    raise
                log.warning("Overpass failed (%s), trying again in %d s", error, 60 * attempt)
                time.sleep(60 * attempt)
        yield [element for element in response.json().get("elements", []) if element.get("geometry")]
        time.sleep(5)


def osm_height(tags: dict) -> float:
    """A building's height in meters from OpenStreetMap tags, or a house's 8 m."""
    for key in ("height", "building:height"):
        value = (tags.get(key) or "").lower().replace("m", "").strip()
        try:
            if float(value) > 0:
                return float(value)
        except ValueError:
            pass
    try:
        levels = float(tags.get("building:levels", ""))
        if levels > 0:
            return levels * 3.2 + 1.5
    except ValueError:
        pass
    return 8.0


def footprints(session=None) -> Iterator[list]:
    return rows(FOOTPRINTS, "the_geom,height_roof,construction_year,feature_code,mappluto_bbl,base_bbl",
                geojson=True, session=session)


def pluto(session=None) -> Iterator[list]:
    return rows(PLUTO, "bbl,bldgclass,landuse,numfloors,yearbuilt,histdist", session=session)


def trees(session=None) -> Iterator[list]:
    return rows(TREES, "location,dbh,genusspecies", where="tpstructure='Full'", session=session)


def parks(session=None) -> Iterator[list]:
    return rows(PARKS, "multipolygon,signname,typecategory", geojson=True, session=session)
