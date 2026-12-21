"""Filler trees for park woods, on a fixed grid so they never move.

NYC Parks' tree list misses most trees deep inside big parks (Central Park's
Ramble has 3). The city's 2017 LiDAR tree canopy shows where those woods
really are. scripts/build_park_canopy.py turns it (once, on a dev PC) into a
small file: which cells of one fixed, city-wide hexagon grid lie in canopy
inside a park. Each such cell holds one filler tree.

Everything about a filler tree comes from its cell number (i, j): where in
the cell it stands, how big it is, its shape and its green. So the same trees
stand in the same places on every build and every visit, with no random
numbers anywhere.

The file is a gzip of whole numbers: for each grid row that has trees, the
row number and runs of neighbouring cells ("from cell 1520, 37 cells"), all
as differences from the previous number, which keeps them small.
"""

import gzip
import math
from collections.abc import Iterator

# The grid: 9 m between trees (a typical crown), rows 7.8 m apart, starting
# south-west of the city. Positions are in meters east and north of ORIGIN on
# a flat map, which is accurate to a few centimeters across New York.
SPACING = 9.0
ROW_HEIGHT = SPACING * math.sqrt(3) / 2
ORIGIN = (-74.30, 40.45)  # lon, lat
METERS_PER_DEG_LAT = 111_034.0
METERS_PER_DEG_LON = 111_320.0 * math.cos(math.radians(40.70))
JITTER = 0.3  # how far (in grid spacings) a tree may stand from its cell's center

MAGIC = b"NYCPC1"  # file format marker and version


def to_meters(lon: float, lat: float) -> tuple[float, float]:
    return ((lon - ORIGIN[0]) * METERS_PER_DEG_LON, (lat - ORIGIN[1]) * METERS_PER_DEG_LAT)


def to_lonlat(x: float, y: float) -> tuple[float, float]:
    return (ORIGIN[0] + x / METERS_PER_DEG_LON, ORIGIN[1] + y / METERS_PER_DEG_LAT)


def cell_center(i: int, j: int) -> tuple[float, float]:
    """Meters east/north of ORIGIN; odd rows shift half a cell (hexagons)."""
    return ((i + 0.5 * (j & 1)) * SPACING, j * ROW_HEIGHT)


def cells_in_row(j: int, x_from: float, x_to: float) -> range:
    """The cells of row j whose centers lie between x_from and x_to (meters)."""
    offset = 0.5 * (j & 1)
    return range(math.ceil(x_from / SPACING - offset), math.floor(x_to / SPACING - offset) + 1)


def cell_hash(i: int, j: int) -> int:
    """A fixed 32-bit "random-looking" number per cell (a standard integer mix)."""
    h = (i * 0x9E3779B1 + j * 0x85EBCA77 + 0x165667B1) & 0xFFFFFFFF
    h ^= h >> 15
    h = (h * 0x2C1B3C6D) & 0xFFFFFFFF
    h ^= h >> 12
    h = (h * 0x297A2D39) & 0xFFFFFFFF
    h ^= h >> 15
    return h


def filler_tree(i: int, j: int) -> tuple[float, float, int]:
    """(lon, lat, seed) of the tree in cell (i, j). The seed's bits pick its
    size, shape and green when the tiles are built."""
    h = cell_hash(i, j)
    x, y = cell_center(i, j)
    dx = ((h & 0xFF) / 255 - 0.5) * 2 * JITTER * SPACING
    dy = (((h >> 8) & 0xFF) / 255 - 0.5) * 2 * JITTER * SPACING
    lon, lat = to_lonlat(x + dx, y + dy)
    return lon, lat, h >> 16


# --- the file ------------------------------------------------------------------------

def _varint(n: int, out: bytearray) -> None:
    while True:
        byte = n & 0x7F
        n >>= 7
        if n:
            out.append(byte | 0x80)
        else:
            out.append(byte)
            return


def _zigzag(n: int) -> int:
    return (n << 1) ^ (n >> 63)


def _unzigzag(n: int) -> int:
    return (n >> 1) ^ -(n & 1)


def merge_runs(cells: list[int]) -> list[tuple[int, int]]:
    """Sorted, merged (start, length) runs for a row's cell numbers."""
    runs: list[list[int]] = []
    for i in sorted(set(cells)):
        if runs and i == runs[-1][0] + runs[-1][1]:
            runs[-1][1] += 1
        else:
            runs.append([i, 1])
    return [(start, length) for start, length in runs]


def encode(rows: dict[int, list[tuple[int, int]]]) -> bytes:
    out = bytearray(MAGIC)
    _varint(len(rows), out)
    previous_row = 0
    for j in sorted(rows):
        runs = rows[j]
        _varint(_zigzag(j - previous_row), out)
        previous_row = j
        _varint(len(runs), out)
        position = 0
        for k, (start, length) in enumerate(runs):
            # The first run's start can be anywhere (even negative), later
            # ones always come after the previous run's end.
            _varint(_zigzag(start - position) if k == 0 else start - position, out)
            _varint(length, out)
            position = start + length
    return gzip.compress(bytes(out), compresslevel=9, mtime=0)


def decode(data: bytes) -> dict[int, list[tuple[int, int]]]:
    raw = gzip.decompress(data)
    if not raw.startswith(MAGIC):
        raise ValueError("not a park canopy file")
    position = len(MAGIC)

    def read() -> int:
        nonlocal position
        result = shift = 0
        while True:
            byte = raw[position]
            position += 1
            result |= (byte & 0x7F) << shift
            if byte < 0x80:
                return result
            shift += 7

    rows: dict[int, list[tuple[int, int]]] = {}
    j = 0
    for _ in range(read()):
        j += _unzigzag(read())
        runs = []
        x = 0
        for k in range(read()):
            step = read()
            start = x + (_unzigzag(step) if k == 0 else step)
            length = read()
            runs.append((start, length))
            x = start + length
        rows[j] = runs
    return rows


def all_cells(rows: dict[int, list[tuple[int, int]]]) -> Iterator[tuple[int, int]]:
    for j, runs in rows.items():
        for start, length in runs:
            for i in range(start, start + length):
                yield i, j
