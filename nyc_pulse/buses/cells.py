"""The city cut into squares, so a phone only downloads the buses and stops it can see.

The squares are ordinary web map tiles: zoom 13 (about 3.7 km wide) for buses, zoom 14
(about 1.8 km) for stops. The browser works out the same squares in static/map/buses.js.
"""

import math

BUS_ZOOM = 13
STOP_ZOOM = 14


def cell(lon: float, lat: float, zoom: int) -> tuple[int, int]:
    n = 2**zoom
    y = (1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2
    return int((lon + 180) / 360 * n), int(y * n)


def cell_name(lon: float, lat: float, zoom: int) -> str:
    return "{}/{}".format(*cell(lon, lat, zoom))
