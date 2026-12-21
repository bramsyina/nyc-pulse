"""Make nyc_pulse/city/data/park_canopy.bin: the woods inside NYC parks.

Run ONCE on a dev PC (never on the server: the source is 667 MB zipped,
1.5 GB unpacked). Inputs:

  1. NYC's "Tree Canopy Change (2010 - 2017)" (NYC Open Data by9k-vhck), a
     6-inch LiDAR canopy map. Download and unzip it, then pass the .gdb folder.
  2. NYC Parks "Parks Properties" (NYC Open Data enfh-gkve), downloaded here.

For every park, each cell of our fixed tree grid (nyc_pulse/city/canopy.py)
whose center lies in the park is checked against the 2017 canopy ("No
Change" and "Gain", not "Loss"): under canopy, it becomes a filler tree.
Parks are handled in squares of CHUNK_FEET, so memory stays small even for
Pelham Bay or the Greenbelt. The output holds only grid cell numbers, so it
stays small too, and the same inputs always give the same file.

    python scripts/build_park_canopy.py path\\to\\NYC_TreeCanopyChange_2010_2017.gdb

Dev-only packages: pyogrio (reads the geodatabase) and pyproj (the city's
coordinates are in feet, NY State Plane Long Island, EPSG:2263).
"""

import argparse
import sys
import time
from collections import defaultdict
from pathlib import Path

import numpy as np
import pyogrio
import requests
import shapely
from pyproj import Transformer
from shapely.geometry import shape

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from nyc_pulse.city import canopy  # noqa: E402
from nyc_pulse.config import USER_AGENT  # noqa: E402

PARKS_URL = "https://data.cityofnewyork.us/resource/enfh-gkve.geojson"
OUT = Path(__file__).resolve().parents[1] / "nyc_pulse" / "city" / "data" / "park_canopy.bin"

TO_FEET = Transformer.from_crs("EPSG:4326", "EPSG:2263", always_xy=True)
FROM_FEET = Transformer.from_crs("EPSG:2263", "EPSG:4326", always_xy=True)


def download_parks() -> list:
    response = requests.get(PARKS_URL, params={"$select": "multipolygon,signname", "$limit": 5000},
                            headers={"User-Agent": USER_AGENT}, timeout=120)
    response.raise_for_status()
    features = response.json()["features"]
    return [(f["properties"].get("signname") or "?", shape(f["geometry"])) for f in features if f["geometry"]]


def feet_to_grid_meters(geometry):
    """EPSG:2263 feet -> lon/lat -> meters on our tree grid."""
    def convert(coords):
        lon, lat = FROM_FEET.transform(coords[:, 0], coords[:, 1])
        return np.column_stack([(np.asarray(lon) - canopy.ORIGIN[0]) * canopy.METERS_PER_DEG_LON,
                                (np.asarray(lat) - canopy.ORIGIN[1]) * canopy.METERS_PER_DEG_LAT])
    return shapely.transform(geometry, convert)


def lonlat_to_feet(geometry):
    def convert(coords):
        x, y = TO_FEET.transform(coords[:, 0], coords[:, 1])
        return np.column_stack([x, y])
    return shapely.transform(geometry, convert)


CHUNK_FEET = 3000.0  # canopy is read in squares this size (about 900 m)


def cells_in(geometry) -> list[tuple[int, int]]:
    """The grid cells (i, j) whose centers lie in geometry (grid meters)."""
    cells = []
    if geometry.is_empty:
        return cells
    minx, miny, maxx, maxy = geometry.bounds
    for j in range(int(miny // canopy.ROW_HEIGHT), int(maxy // canopy.ROW_HEIGHT) + 2):
        y = j * canopy.ROW_HEIGHT
        if not miny <= y <= maxy:
            continue
        cut = geometry.intersection(shapely.LineString([(minx - 1, y), (maxx + 1, y)]))
        for piece in getattr(cut, "geoms", [cut]):
            if piece.is_empty or piece.geom_type != "LineString":
                continue
            xs = [x for x, _ in piece.coords]
            cells.extend((i, j) for i in canopy.cells_in_row(j, min(xs), max(xs)))
    return cells


def grid_meters_to_feet(xy: np.ndarray) -> np.ndarray:
    lon = xy[:, 0] / canopy.METERS_PER_DEG_LON + canopy.ORIGIN[0]
    lat = xy[:, 1] / canopy.METERS_PER_DEG_LAT + canopy.ORIGIN[1]
    x, y = TO_FEET.transform(lon, lat)
    return np.column_stack([x, y])


def wooded_cells(gdb: Path, cells: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """The cells whose centers are under 2017 canopy."""
    centers = grid_meters_to_feet(np.array([canopy.cell_center(i, j) for i, j in cells]))
    chunk = np.floor(centers / CHUNK_FEET).astype(np.int64)
    keys = chunk[:, 0] * 1_000_003 + chunk[:, 1]
    found = []
    for key in np.unique(keys):
        members = np.nonzero(keys == key)[0]
        points = shapely.points(centers[members])
        x0, y0 = centers[members].min(axis=0) - 1
        x1, y1 = centers[members].max(axis=0) + 1
        _, _, geometry, _ = pyogrio.raw.read(gdb, columns=["Class"], bbox=(x0, y0, x1, y1),
                                             where="Class <> 'Loss'")
        if len(geometry) == 0:
            continue
        tree = shapely.STRtree(shapely.make_valid(shapely.from_wkb(geometry)))
        hits = np.unique(tree.query(points, predicate="intersects")[0])
        found.extend(cells[members[h]] for h in hits)
    return found


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("gdb", type=Path, help="the unzipped NYC_TreeCanopyChange_2010_2017.gdb folder")
    args = parser.parse_args()

    # Holes in canopy shapes are clearings; keep them (don't let GDAL guess).
    pyogrio.set_gdal_config_options({"OGR_ORGANIZE_POLYGONS": "ONLY_CCW"})
    parks = download_parks()
    print(f"{len(parks)} park properties")
    rows: dict[int, list[int]] = defaultdict(list)
    started = time.monotonic()
    for n, (name, park) in enumerate(sorted(parks, key=lambda p: -p[1].area), 1):
        park_grid = feet_to_grid_meters(shapely.make_valid(lonlat_to_feet(park)))
        cells = cells_in(park_grid)
        woods = wooded_cells(args.gdb, cells) if cells else []
        for i, j in woods:
            rows[j].append(i)
        if n <= 15 or n % 100 == 0:
            print(f"  {n:>4} {name[:40]:40} {len(woods):>7} of {len(cells):>7} cells wooded"
                  f"  ({time.monotonic() - started:.0f} s)", flush=True)
    merged = {j: canopy.merge_runs(cells) for j, cells in rows.items() if cells}
    data = canopy.encode(merged)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_bytes(data)
    count = sum(length for runs in merged.values() for _, length in runs)
    print(f"{count} filler trees in {len(merged)} grid rows -> {OUT} ({len(data) / 1024:.0f} KB)")


if __name__ == "__main__":
    main()
