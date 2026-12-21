"""Cutting the city into vector tiles, with less detail the further out you zoom.

Coordinates are "mercator units": Web Mercator scaled to 0..1 across the
world, the grid map tiles are cut from. Tile (z, x, y) covers x/2^z..(x+1)/2^z.

Level of detail (what each zoom gets):

    zoom 10-11  city blocks as simple massing: each block's buildings merged
                per height band (low, mid, high, tower), at the band's average
                height. The whole city in 3D, light enough to load at once.
    zoom 12-13  the same massing, with finer outlines.
    zoom 14     every real building, outlines simplified to about 1.5 m,
                small sheds and garages left out.
    zoom 15     every building at full detail (MapLibre zooms in further by
                enlarging zoom-15 tiles).

Trees: individual trees at zoom 15; thinned trees for the soft canopy below.
"""

import math
from collections import defaultdict

import numpy as np
import shapely

from nyc_pulse.city import mvt
from nyc_pulse.city.classify import STYLE

EXTENT = mvt.EXTENT
BUFFER = 64  # tile units drawn past the edge, so outlines don't show seams
EARTH = 40_075_016.7  # meters around the equator
NYC_LAT = 40.7

MIN_ZOOM, MASS_MAX_ZOOM, MAX_ZOOM = 10, 13, 15
BANDS = [12, 30, 60, 120]  # meters: below 12, 12-30, 30-60, 60-120, 120 and up

# How much outlines are simplified, in tile units. The map draws a tile 512
# pixels wide, so 8 units are one screen pixel at the tile's own zoom; half a
# pixel of rounding can't be seen. (1 unit at zoom 15 is about 7 cm.)
SIMPLIFY = {10: 8.0, 11: 7.0, 12: 4.0, 13: 3.0, 14: 2.0, 15: 1.0}  # 10-11: the overview, a pixel is fine
# Massing: gaps and notches narrower than twice this (m) are closed, so a
# block reads as one simple shape without its back yards and air shafts.
CLOSE_GAPS_M = 3.0
# Massing pieces smaller than this (m²) are left out when zoomed far out.
MIN_MASS_AREA = {10: 2500, 11: 1200, 12: 300, 13: 150}
MIN_BUILDING_AREA_Z14 = 25
# Canopy (zoomed out): one tree per grid cell of this many meters.
CANOPY_CELL = {12: 40.0, 13: 20.0, 14: 10.0}  # from zoom 12: further out the parks' own green is enough


def meters_to_units(meters: float) -> float:
    """Meters on the ground in New York -> mercator units."""
    return meters / (EARTH * math.cos(math.radians(NYC_LAT)))


def mercator(lon, lat):
    lon = np.asarray(lon, dtype=float)
    lat = np.clip(np.asarray(lat, dtype=float), -85.0511, 85.0511)
    x = (lon + 180.0) / 360.0
    y = (1.0 - np.log(np.tan(np.radians(lat)) + 1.0 / np.cos(np.radians(lat))) / math.pi) / 2.0
    return x, y


def lonlat_to_mercator(geometry):
    def convert(coords):
        x, y = mercator(coords[:, 0], coords[:, 1])
        return np.column_stack([x, y])
    return shapely.transform(geometry, convert)


def tile_box(z: int, x: int, y: int, buffer: float = 0.0) -> tuple[float, float, float, float]:
    """A tile's bounds in mercator units (buffer in tile units)."""
    size = 1.0 / (1 << z)
    pad = size * buffer / EXTENT
    return (x * size - pad, y * size - pad, (x + 1) * size + pad, (y + 1) * size + pad)


def tiles_in(bounds: tuple[float, float, float, float], z: int):
    """All tiles at zoom z touching bounds (mercator units)."""
    n = 1 << z
    x0, y0, x1, y1 = bounds
    for x in range(max(0, int(x0 * n)), min(n - 1, int(x1 * n)) + 1):
        for y in range(max(0, int(y0 * n)), min(n - 1, int(y1 * n)) + 1):
            yield x, y


def to_tile_units(geometry, z: int, x: int, y: int):
    scale = (1 << z) * EXTENT
    return shapely.transform(geometry, lambda c: c * scale - np.array([x * EXTENT, y * EXTENT]))


def polygons_for_tile(geometry, z: int, x: int, y: int) -> list:
    """Clip, simplify and round a mercator polygon for one tile -> mvt polygons."""
    g = shapely.clip_by_rect(to_tile_units(geometry, z, x, y), -BUFFER, -BUFFER, EXTENT + BUFFER, EXTENT + BUFFER)
    if g.is_empty:
        return []
    g = shapely.simplify(g, SIMPLIFY[z], preserve_topology=True)
    if not g.is_valid:
        g = shapely.make_valid(g)  # a few city footprints cross themselves
    try:
        g = shapely.set_precision(g, 1.0)  # whole tile units, still a valid shape
    except shapely.errors.GEOSException:
        g = shapely.set_precision(shapely.buffer(g, 0), 1.0, mode="pointwise")
    polygons = []
    for part in getattr(g, "geoms", [g]):
        if part.geom_type != "Polygon" or part.is_empty:
            continue
        rings = [[(int(px), int(py)) for px, py in part.exterior.coords]]
        rings += [[(int(px), int(py)) for px, py in hole.coords] for hole in part.interiors]
        polygons.append(rings)
    return polygons


def band_of(height_m: float) -> int:
    return sum(height_m >= limit for limit in BANDS)


def massing(buildings: list[tuple]) -> list[tuple]:
    """Merge buildings per city block and height band.

    buildings: (geometry in mercator units, height m, style number, block key).
    Returns (geometry, height m, style number): one piece per block and band,
    at the band's area-weighted average height, painted in the style that
    covers most of it."""
    groups = defaultdict(list)
    for geometry, height, style, block in buildings:
        if style == STYLE["small"]:
            continue
        groups[(block, band_of(height))].append((geometry, height, style))
    pieces = []
    for members in groups.values():
        areas = np.array([g.area for g, _, _ in members])
        if areas.sum() <= 0:
            continue
        heights = np.array([h for _, h, _ in members])
        by_style = defaultdict(float)
        for (_, _, style), area in zip(members, areas):
            by_style[style] += area
        merged = shapely.union_all([g for g, _, _ in members], grid_size=meters_to_units(0.05))
        close = meters_to_units(CLOSE_GAPS_M)
        merged = shapely.buffer(shapely.buffer(merged, close, join_style="mitre"), -close, join_style="mitre")
        if merged.is_empty:
            continue
        pieces.append((merged, float((heights * areas).sum() / areas.sum()), max(by_style, key=by_style.get)))
    return pieces


def building_features(items: list[tuple], z: int, x: int, y: int, min_area_m2: float = 0.0) -> list[mvt.Feature]:
    """(geometry, height, style) -> features for one tile."""
    min_area = meters_to_units(math.sqrt(min_area_m2)) ** 2 if min_area_m2 else 0.0
    features = []
    for geometry, height, style in items:
        if min_area and geometry.area < min_area:
            continue
        polygons = polygons_for_tile(geometry, z, x, y)
        if polygons:
            features.append(mvt.Feature(mvt.POLYGON, polygons, {"h": max(1, round(height)), "s": style}))
    return features


def tree_features(trees: np.ndarray, z: int, x: int, y: int) -> list[mvt.Feature]:
    """trees: rows of (mx, my, size, kind, green, filler) -> point features.

    At zoom 15 every tree; further out one tree per grid cell (CANOPY_CELL),
    the biggest, which the map draws as soft canopy."""
    if not len(trees):
        return []
    box = tile_box(z, x, y)
    inside = (trees[:, 0] >= box[0]) & (trees[:, 0] < box[2]) & (trees[:, 1] >= box[1]) & (trees[:, 1] < box[3])
    trees = trees[inside]
    if z < MAX_ZOOM and len(trees):
        cell = meters_to_units(CANOPY_CELL[z])
        keys = np.floor(trees[:, 0] / cell).astype(np.int64) * 1_000_003 + np.floor(trees[:, 1] / cell).astype(np.int64)
        order = np.lexsort((-trees[:, 2], keys))  # per cell, biggest tree first
        _, first = np.unique(keys[order], return_index=True)
        trees = trees[order[first]]
    scale = (1 << z) * EXTENT
    features = []
    for mx, my, size, kind, green, filler in trees:
        px, py = int(mx * scale - x * EXTENT), int(my * scale - y * EXTENT)
        properties = {"s": int(size)}
        if z == MAX_ZOOM:
            properties.update({"k": int(kind), "g": int(green)})
            if filler:
                properties["f"] = 1
        features.append(mvt.Feature(mvt.POINT, [(px, py)], properties))
    return features
