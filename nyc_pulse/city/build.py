"""Build the city tiles: buildings and trees for the street-level map.

    python -m nyc_pulse.city.build              build a new version and switch to it
    python -m nyc_pulse.city.build --list       show the versions on disk
    python -m nyc_pulse.city.build --use V      switch back to version V (rollback)
    python -m nyc_pulse.city.build --area -74.02,40.70,-73.96,40.76
                                                a small test build (one corner of the city)

On the server it runs monthly at night (scripts/build-tiles.sh, cron) in its
own container with a memory limit and low CPU priority, so the live site
never notices. The steps:

  1. Check there's enough free disk; stop calmly if not.
  2. Download PLUTO, the footprints, the tree list and the parks (sources.py).
  3. Sort every building into its zoom-12 tile ("bucket", on disk, so memory
     stays small), with its height, style (classify.py) and city block.
  4. Per bucket: write its tiles from zoom 12 to 15 (tiles.py); then the
     whole-city tiles at zooms 10 and 11.
  5. Check the new set (enough tiles, Midtown's skyline is there, tiles read
     back). Only then point current.json at it. Keep the previous version for
     a rollback; delete anything older.

Tiles go to <out>/<version>/<z>/<x>/<y>.pbf, gzip-compressed. Versions are
build times, so every build has new URLs and caches never mix versions.
"""

import argparse
import gzip
import json
import logging
import os
import pickle
import shutil
import time
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import requests
import shapely
from shapely.strtree import STRtree

from nyc_pulse.city import canopy, classify, mvt, sources, tiles, trees
from nyc_pulse.config import CITY_TILES_DIR

log = logging.getLogger("city")

CANOPY_FILE = Path(__file__).resolve().parent / "data" / "park_canopy.bin"
DEFAULT_OUT = CITY_TILES_DIR
BUCKET_ZOOM = 12
NYC_BOUNDS = (-74.2591, 40.4774, -73.7004, 40.9176)  # lon/lat: the five boroughs
MIN_FREE_GB = 3.0
KEEP_VERSIONS = 2  # the live one and the one before it
CURRENT = "current.json"

# Checks before a full build goes live.
MIN_TILES_FULL = 1500
MIDTOWN = (-73.9857, 40.7484)  # the Empire State Building: its roof is 381 m up
MIN_MIDTOWN_HEIGHT = 300


class BuildError(Exception):
    """The build can't finish safely; the live version stays as it is."""


# --- small helpers -------------------------------------------------------------------

def peak_memory_mb() -> float:
    try:
        import resource
        return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024  # Linux: kilobytes
    except ImportError:  # Windows, for local runs
        import ctypes
        from ctypes import wintypes

        class Counters(ctypes.Structure):
            _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                        ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                        ("a", ctypes.c_size_t), ("b", ctypes.c_size_t), ("c", ctypes.c_size_t),
                        ("d", ctypes.c_size_t), ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t)]
        counters = Counters()
        counters.cb = ctypes.sizeof(Counters)
        process = ctypes.windll.kernel32.GetCurrentProcess
        process.restype = wintypes.HANDLE
        get = ctypes.windll.psapi.GetProcessMemoryInfo
        get.argtypes = [wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD]
        get(process(), ctypes.byref(counters), counters.cb)
        return counters.PeakWorkingSetSize / 2**20


def log_memory(stage: str) -> None:
    log.info("memory: %.0f MB at most so far (after %s)", peak_memory_mb(), stage)


def _int(value) -> int | None:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return None


def _float(value) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def bbl_of(*values) -> int | None:
    for value in values:
        number = _int(value)
        if number and number > 1_000_000_000:
            return number
    return None


def within(area: tuple | None, column: str, point: bool = False) -> str | None:
    """A Socrata filter for a test area (None for the whole city)."""
    if not area:
        return None
    lon0, lat0, lon1, lat1 = area
    if point:
        return f"latitude between {lat0} and {lat1} and longitude between {lon0} and {lon1}"
    return f"within_box({column},{lat1},{lon0},{lat0},{lon1})"


# --- steps ---------------------------------------------------------------------------

EMPTY_TILE = "empty.pbf"


def write_empty_tile(out: Path) -> None:
    """The tile served where there's nothing (open water): a valid, empty gzip file."""
    path = out / EMPTY_TILE
    if not path.exists():
        path.write_bytes(gzip.compress(b"", mtime=0))


def check_disk(out: Path, min_free_gb: float) -> None:
    out.mkdir(parents=True, exist_ok=True)
    free = shutil.disk_usage(out).free / 2**30
    if free < min_free_gb:
        raise BuildError(f"only {free:.1f} GB free on the disk, the build needs {min_free_gb:.1f} GB")
    log.info("disk: %.1f GB free", free)


def load_pluto(area) -> dict[int, tuple]:
    lots = {}
    for page in sources.rows(sources.PLUTO, "bbl,bldgclass,landuse,numfloors,yearbuilt,histdist",
                             where=within(area, "", point=True)):
        for row in page:
            bbl = bbl_of(row.get("bbl"))
            if bbl:
                histdist = row.get("histdist")
                lots[bbl] = (row.get("bldgclass"), _int(row.get("landuse")), _float(row.get("numfloors")),
                             _int(row.get("yearbuilt")), histdist and histdist.lower())
    log.info("PLUTO: %d tax lots", len(lots))
    return lots


class Buckets:
    """Buildings sorted into zoom-12 tiles, in files on disk."""

    def __init__(self, folder: Path):
        self.folder = folder
        folder.mkdir(parents=True, exist_ok=True)
        self.keys: set[tuple[int, int]] = set()

    def path(self, key):
        return self.folder / f"{key[0]}_{key[1]}.pkl"

    def add(self, grouped: dict) -> None:
        for key, records in grouped.items():
            with open(self.path(key), "ab") as file:
                pickle.dump(records, file, protocol=pickle.HIGHEST_PROTOCOL)
            self.keys.add(key)

    def load(self, key) -> list:
        records = []
        with open(self.path(key), "rb") as file:
            while True:
                try:
                    records.extend(pickle.load(file))
                except EOFError:
                    return records


def import_buildings(area, lots: dict, buckets: Buckets) -> dict:
    counts = defaultdict(int)
    for page in sources.rows(sources.FOOTPRINTS,
                             "the_geom,height_roof,construction_year,feature_code,mappluto_bbl,base_bbl",
                             where=within(area, "the_geom"), geojson=True):
        grouped = defaultdict(list)
        geometries = shapely.from_geojson([json.dumps(f["geometry"]) for f in page if f.get("geometry")],
                                          on_invalid="ignore")
        features = [f for f in page if f.get("geometry")]
        geometries = tiles.lonlat_to_mercator(geometries)
        for feature, geometry in zip(features, geometries):
            if geometry is None or geometry.is_empty:
                counts["no shape"] += 1
                continue
            if not geometry.is_valid:
                geometry = shapely.make_valid(geometry)
            p = feature["properties"]
            bbl = bbl_of(p.get("mappluto_bbl"), p.get("base_bbl"))
            lot = lots.get(bbl, (None,) * 5)
            building = classify.Building(height_ft=_float(p.get("height_roof")), year=_int(p.get("construction_year")),
                                         feature_code=_int(p.get("feature_code")), bldgclass=lot[0], landuse=lot[1],
                                         floors=lot[2], yearbuilt=lot[3], histdist=lot[4])
            style = classify.style_of(building)
            counts[style] += 1
            block = bbl // 10_000 if bbl else -counts["total"]  # no lot: its own block
            counts["total"] += 1
            record = (shapely.to_wkb(geometry), round(classify.height_m(building), 1), classify.STYLE[style], block)
            for key in tiles.tiles_in(geometry.bounds, BUCKET_ZOOM):
                grouped[key].append(record)
        buckets.add(grouped)
        log.info("footprints: %d buildings so far", counts["total"])
    return dict(counts)


NJ_LAST = "nj-last.json.gz"  # New Jersey's last good download, for when Overpass is down


def nj_shapes(out: Path) -> list:
    """The New Jersey waterfront from OpenStreetMap: [height in m, [[lon, lat], ...]] per building."""
    saved = out / NJ_LAST
    try:
        shapes = []
        for page in sources.nj_buildings():
            for element in page:
                points = [[p["lon"], p["lat"]] for p in element["geometry"]]
                if len(points) >= 4:
                    shapes.append([round(sources.osm_height(element.get("tags", {})), 1), points])
        temporary = out / f"{NJ_LAST}.new"
        temporary.write_bytes(gzip.compress(json.dumps(shapes, separators=(",", ":")).encode()))
        os.replace(temporary, saved)
        return shapes
    except requests.RequestException as error:
        if not saved.exists():
            raise BuildError(f"OpenStreetMap's Overpass server is down and there's no earlier copy: {error}") from error
        log.warning("Overpass is down (%s): using New Jersey's last good download", error)
        return json.loads(gzip.decompress(saved.read_bytes()))


def import_nj_buildings(out: Path, buckets: Buckets) -> int:
    """The New Jersey waterfront, in the plain style."""
    count = 0
    plain = classify.STYLE["plain"]
    grouped = defaultdict(list)
    for height, points in nj_shapes(out):
        geometry = shapely.Polygon(points)
        if not geometry.is_valid:
            geometry = shapely.make_valid(geometry)
        geometry = tiles.lonlat_to_mercator(geometry)
        if geometry.is_empty:
            continue
        count += 1
        # Each building is its own "block": no lot numbers to group by here.
        record = (shapely.to_wkb(geometry), height, plain, -(10**9 + count))
        for key in tiles.tiles_in(geometry.bounds, BUCKET_ZOOM):
            grouped[key].append(record)
    buckets.add(grouped)
    log.info("New Jersey waterfront: %d buildings from OpenStreetMap", count)
    return count


def load_trees(area, canopy_file: Path) -> np.ndarray:
    """All trees as rows of (mx, my, size, kind, green, filler)."""
    rows = []
    for page in sources.rows(sources.TREES, "location,dbh,genusspecies",
                             where=" and ".join(filter(None, ["tpstructure='Full'", within(area, "location")]))):
        for row in page:
            location = row.get("location") or {}
            coordinates = location.get("coordinates")
            if not coordinates:
                continue
            lon, lat = coordinates
            rows.append((lon, lat, trees.size_of(_float(row.get("dbh"))), trees.kind_of(row.get("genusspecies")),
                         trees.green_of(lon, lat), 0))
    real = len(rows)
    real_points = np.array([r[:2] for r in rows]) if rows else np.zeros((0, 2))
    # Filler trees in park woods, except where a real tree already stands close by.
    near = STRtree(shapely.points(real_points)) if real else None
    lon0, lat0, lon1, lat1 = area or NYC_BOUNDS
    added = 0
    for i, j in canopy.all_cells(canopy.decode(canopy_file.read_bytes())):
        lon, lat, seed = canopy.filler_tree(i, j)
        if not (lon0 <= lon <= lon1 and lat0 <= lat <= lat1):
            continue
        if near is not None and len(near.query(shapely.Point(lon, lat), predicate="dwithin", distance=5e-5)):
            continue  # a real tree within about 5 m
        size, kind, green = trees.filler_look(seed)
        rows.append((lon, lat, size, kind, green, 1))
        added += 1
    log.info("trees: %d from NYC Parks, %d filler trees in park woods", real, added)
    data = np.array(rows, dtype=float) if rows else np.zeros((0, 6))
    if len(data):
        data[:, 0], data[:, 1] = tiles.mercator(data[:, 0], data[:, 1])
    return data


class TileWriter:
    def __init__(self, folder: Path):
        self.folder = folder
        self.count = defaultdict(int)
        self.bytes = 0

    def write(self, z: int, x: int, y: int, layers: dict) -> None:
        layers = {name: features for name, features in layers.items() if features}
        if not layers:
            return
        data = gzip.compress(mvt.encode(layers), compresslevel=6, mtime=0)
        path = self.folder / str(z) / str(x) / f"{y}.pbf"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        self.count[z] += 1
        self.bytes += len(data)


def write_bucket(key, records: list, tree_rows: np.ndarray, writer: TileWriter) -> list:
    """Write the zoom 12-15 tiles of one bucket; returns its massing for zooms 10-11."""
    geometries = shapely.from_wkb([r[0] for r in records])
    buildings = [(g, r[1], r[2], r[3]) for g, r in zip(geometries, records)]
    pieces = tiles.massing(buildings)
    piece_tree = STRtree([p[0] for p in pieces]) if pieces else None
    building_tree = STRtree(geometries) if len(geometries) else None
    bx, by = key
    for z in range(BUCKET_ZOOM, tiles.MAX_ZOOM + 1):
        step = 1 << (z - BUCKET_ZOOM)
        for x in range(bx * step, (bx + 1) * step):
            for y in range(by * step, (by + 1) * step):
                box = shapely.box(*tiles.tile_box(z, x, y, tiles.BUFFER))
                if z <= tiles.MASS_MAX_ZOOM:
                    chosen = [pieces[i] for i in piece_tree.query(box)] if piece_tree else []
                    features = tiles.building_features(chosen, z, x, y, tiles.MIN_MASS_AREA[z])
                else:
                    chosen = [buildings[i] for i in building_tree.query(box)] if building_tree else []
                    if z == 14:
                        chosen = [b for b in chosen if b[2] != classify.STYLE["small"]]
                    features = tiles.building_features([(g, h, s) for g, h, s, _ in chosen], z, x, y,
                                                       tiles.MIN_BUILDING_AREA_Z14 if z == 14 else 0)
                writer.write(z, x, y, {"buildings": features, "trees": tiles.tree_features(tree_rows, z, x, y)})
    # This bucket's share of the city-wide massing: cut to its own tile, simpler outlines.
    box = tiles.tile_box(BUCKET_ZOOM, bx, by)
    tolerance = tiles.meters_to_units(8.0)
    out = []
    for geometry, height, style in pieces:
        part = shapely.clip_by_rect(geometry, *box)
        if not part.is_empty:
            out.append((shapely.simplify(part, tolerance, preserve_topology=True), height, style))
    return out


def write_overview(pieces: list, tree_rows: np.ndarray, writer: TileWriter) -> None:
    if not pieces:
        return
    index = STRtree([p[0] for p in pieces])
    bounds = shapely.total_bounds([p[0] for p in pieces])
    for z in (10, 11):
        for x, y in tiles.tiles_in(tuple(bounds), z):
            box = shapely.box(*tiles.tile_box(z, x, y, tiles.BUFFER))
            chosen = [pieces[i] for i in index.query(box)]
            writer.write(z, x, y, {"buildings": tiles.building_features(chosen, z, x, y, tiles.MIN_MASS_AREA[z])})


def check(folder: Path, writer: TileWriter, full: bool) -> None:
    total = sum(writer.count.values())
    if total == 0:
        raise BuildError("no tiles were written")
    if full and total < MIN_TILES_FULL:
        raise BuildError(f"only {total} tiles; a full build has more than {MIN_TILES_FULL}")
    for z in range(tiles.MIN_ZOOM, tiles.MAX_ZOOM + 1):
        if full and not writer.count.get(z):
            raise BuildError(f"no tiles at zoom {z}")
    if full:
        mx, my = tiles.mercator(*MIDTOWN)
        n = 1 << tiles.MAX_ZOOM
        path = folder / str(tiles.MAX_ZOOM) / str(int(mx * n)) / f"{int(my * n)}.pbf"
        if not path.exists():
            raise BuildError("Midtown's tile is missing")
        layers = mvt.decode(gzip.decompress(path.read_bytes()))
        tallest = max((f.properties.get("h", 0) for f in layers.get("buildings", [])), default=0)
        if tallest < MIN_MIDTOWN_HEIGHT:
            raise BuildError(f"Midtown's tallest building is only {tallest} m")
    # Every zoom's first tile must read back.
    for z in sorted(writer.count):
        first = next((folder / str(z)).rglob("*.pbf"))
        mvt.decode(gzip.decompress(first.read_bytes()))


def versions(out: Path) -> list[str]:
    return sorted(p.name for p in out.iterdir() if p.is_dir() and p.name[:8].isdigit() and "." not in p.name)


def current_version(out: Path) -> str | None:
    try:
        return json.loads((out / CURRENT).read_text())["version"]
    except (OSError, ValueError, KeyError):
        return None


def switch_to(out: Path, version: str, info: dict | None = None) -> None:
    """Point current.json at a version, in one step (write a temp file, then rename)."""
    if not (out / version).is_dir():
        raise BuildError(f"there's no version {version}")
    info = info or json.loads((out / version / "info.json").read_text())
    temporary = out / f"{CURRENT}.new"
    temporary.write_text(json.dumps(info, indent=1))
    os.replace(temporary, out / CURRENT)
    log.info("live version: %s", version)


def prune(out: Path, keep: int) -> None:
    live = current_version(out)
    old = [v for v in versions(out) if v != live]
    for version in old[: max(0, len(old) - (keep - 1))]:
        shutil.rmtree(out / version, ignore_errors=True)
        log.info("deleted old version %s", version)
    for leftover in out.glob("*.partial"):
        shutil.rmtree(leftover, ignore_errors=True)


def build(out: Path, area=None, canopy_file: Path = CANOPY_FILE, min_free_gb: float = MIN_FREE_GB,
          keep: int = KEEP_VERSIONS) -> dict:
    started = time.monotonic()
    check_disk(out, min_free_gb)
    write_empty_tile(out)
    version = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    work = out / "_work"
    shutil.rmtree(work, ignore_errors=True)
    target = out / f"{version}.partial"
    try:
        buckets = Buckets(work / "buckets")
        # New Jersey first: Overpass is a busy free service, so if it's down we
        # know before downloading the whole city. Test builds stay in the city.
        nj_count = import_nj_buildings(out, buckets) if area is None else 0
        log_memory("New Jersey")
        lots = load_pluto(area)
        log_memory("PLUTO")
        counts = import_buildings(area, lots, buckets)
        del lots
        if nj_count:
            counts["plain"] = nj_count
            counts["total"] += nj_count
        log.info("buildings by style: %s", {k: v for k, v in counts.items() if k in classify.STYLE})
        log_memory("buildings")
        tree_rows = load_trees(area, canopy_file)
        log_memory("trees")
        writer = TileWriter(target)
        overview = []
        for number, key in enumerate(sorted(buckets.keys), 1):
            box = tiles.tile_box(BUCKET_ZOOM, *key)
            inside = ((tree_rows[:, 0] >= box[0]) & (tree_rows[:, 0] < box[2]) &
                      (tree_rows[:, 1] >= box[1]) & (tree_rows[:, 1] < box[3])) if len(tree_rows) else []
            overview += write_bucket(key, buckets.load(key), tree_rows[inside] if len(tree_rows) else tree_rows, writer)
            log.info("bucket %d/%d (%d,%d) done, %d tiles so far", number, len(buckets.keys), key[0], key[1],
                     sum(writer.count.values()))
        log_memory("zooms 12-15")
        write_overview(overview, tree_rows, writer)
        check(target, writer, full=area is None)
        info = {"version": version, "built": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "minzoom": tiles.MIN_ZOOM, "maxzoom": tiles.MAX_ZOOM, "bounds": list(area or NYC_BOUNDS),
                "tiles": dict(sorted(writer.count.items())), "bytes": writer.bytes,
                "buildings": counts.get("total", 0), "trees": int(len(tree_rows)),
                "seconds": round(time.monotonic() - started), "peak_memory_mb": round(peak_memory_mb())}
        (target / "info.json").write_text(json.dumps(info, indent=1))
        os.replace(target, out / version)
        switch_to(out, version, info)
        prune(out, keep)
        log.info("done: %s", info)
        return info
    except BaseException:
        shutil.rmtree(target, ignore_errors=True)
        raise
    finally:
        shutil.rmtree(work, ignore_errors=True)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Build the city tiles (buildings and trees).")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--area", help="lon0,lat0,lon1,lat1: a small test build")
    parser.add_argument("--min-free-gb", type=float, default=MIN_FREE_GB)
    parser.add_argument("--keep", type=int, default=KEEP_VERSIONS)
    parser.add_argument("--use", metavar="VERSION", help="switch back to an earlier version")
    parser.add_argument("--list", action="store_true", help="show the versions on disk")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S")
    if hasattr(os, "nice"):
        os.nice(19)  # lowest CPU priority: the website and fetcher always go first
    try:
        if args.list:
            live = current_version(args.out)
            for version in versions(args.out):
                print(version, "(live)" if version == live else "")
            return 0
        if args.use:
            switch_to(args.out, args.use)
            return 0
        area = tuple(float(v) for v in args.area.split(",")) if args.area else None
        build(args.out, area, min_free_gb=args.min_free_gb, keep=args.keep)
        return 0
    except BuildError as error:
        log.error("build stopped, the live tiles are unchanged: %s", error)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
