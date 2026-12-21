"""Our own areas for "which part of town has bikes": a honeycomb of hexagons.

Neighborhood borders would need someone else's boundary data, and they vary a
lot in size. Equal hexagons about 520 m across are simple, fair and ours.

The math works on a flat map around the middle of the city (fine at this
size), with "pointy-top" hexagons and axial coordinates q and r: see
https://www.redblobgames.com/grids/hexagons/ for the idea.
"""

import math

CENTER_LAT, CENTER_LON = 40.73, -73.95
HEX_RADIUS_M = 300  # center to corner; flat side to flat side is about 520 m
METERS_PER_DEGREE_LAT = 110_540
METERS_PER_DEGREE_LON = 111_320 * math.cos(math.radians(CENTER_LAT))
SQRT3 = math.sqrt(3)


def _to_meters(lat: float, lon: float) -> tuple[float, float]:
    return (lon - CENTER_LON) * METERS_PER_DEGREE_LON, (lat - CENTER_LAT) * METERS_PER_DEGREE_LAT


def _to_degrees(x: float, y: float) -> tuple[float, float]:
    return CENTER_LAT + y / METERS_PER_DEGREE_LAT, CENTER_LON + x / METERS_PER_DEGREE_LON


def area_of(lat: float, lon: float) -> str:
    """The hexagon a point falls in, as "q,r"."""
    x, y = _to_meters(lat, lon)
    q = (SQRT3 / 3 * x - y / 3) / HEX_RADIUS_M
    r = (2 / 3 * y) / HEX_RADIUS_M
    # Round to the nearest hexagon: round all three cube coordinates, then fix
    # the one that moved most so they still add up to zero.
    s = -q - r
    rq, rr, rs = round(q), round(r), round(s)
    dq, dr, ds = abs(rq - q), abs(rr - r), abs(rs - s)
    if dq > dr and dq > ds:
        rq = -rr - rs
    elif dr > ds:
        rr = -rq - rs
    return f"{rq},{rr}"


def area_outline(area: str) -> list[list[float]]:
    """The hexagon's corners as a closed GeoJSON ring of [lon, lat]."""
    q, r = (int(part) for part in area.split(","))
    cx = HEX_RADIUS_M * SQRT3 * (q + r / 2)
    cy = HEX_RADIUS_M * 1.5 * r
    ring = []
    for corner in range(7):  # 6 corners, then the first again to close the ring
        angle = math.radians(60 * (corner % 6) - 30)
        lat, lon = _to_degrees(cx + HEX_RADIUS_M * math.cos(angle), cy + HEX_RADIUS_M * math.sin(angle))
        ring.append([round(lon, 5), round(lat, 5)])
    return ring
