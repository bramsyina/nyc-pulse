"""Read NOAA's MRMS radar files: just enough GRIB2 for them, and only for New York.

GRIB2 is the weather world's file format: a file is a row of numbered
"sections". MRMS files hold one grid of the whole US (7000 x 3500 cells of
0.01 degree, about 1 km), and pack the numbers as a PNG picture (GRIB2's
"template 5.41"). So we:

1. walk the sections to find the time (section 1), the grid (3), how to turn
   pixel values into real numbers (5) and the picture itself (7);
2. let Pillow decode the PNG (fast, in C: about 0.2 s), cut out New York, and
   turn the pixels into numbers: value = (R + pixel * 2^E) / 10^D.

Anything we don't understand raises GribError, and the job just tries again
next time (a format change shouldn't take the site down).
"""

import gzip
import io
import struct
from dataclasses import dataclass
from datetime import datetime, timezone

from PIL import Image

# New York City with Jersey City and Hoboken, plus a little margin.
NYC_BOX = {"north": 40.93, "south": 40.48, "west": -74.28, "east": -73.68}


class GribError(ValueError):
    pass


@dataclass
class Grid:
    """A cut-out of a GRIB2 grid. values[row][col]; row 0 is the north edge."""

    time: datetime
    north: float  # latitude of the first row
    west: float  # longitude of the first column (-180..180)
    step: float  # degrees between cells
    values: list[list[float]]


def _signed(raw: int, bits: int = 16) -> int:
    """GRIB2 writes negative whole numbers as "sign bit + size", not two's complement."""
    sign = 1 << (bits - 1)
    return -(raw & (sign - 1)) if raw & sign else raw


def _sections(data: bytes) -> dict[int, bytes]:
    if data[:4] != b"GRIB" or data[7] != 2:
        raise GribError("not a GRIB2 file")
    sections, position = {}, 16
    while data[position:position + 4] != b"7777":
        if position + 5 > len(data):
            raise GribError("file ends early")
        length, number = struct.unpack(">IB", data[position:position + 5])
        if length < 5:
            raise GribError("bad section length")
        sections.setdefault(number, data[position:position + length])  # first message only
        position += length
    return sections


def read_grid(compressed: bytes, box: dict = NYC_BOX) -> Grid:
    """Decode a gzipped MRMS GRIB2 file and cut out `box`."""
    try:
        data = gzip.decompress(compressed)
    except OSError as error:
        raise GribError("not gzip") from error
    sections = _sections(data)
    for needed in (1, 3, 5, 6, 7):
        if needed not in sections:
            raise GribError(f"section {needed} missing")

    year, month, day, hour, minute, second = struct.unpack(">HBBBBB", sections[1][12:19])
    time = datetime(year, month, day, hour, minute, second, tzinfo=timezone.utc)

    grid = sections[3]
    if struct.unpack(">H", grid[12:14])[0] != 0:
        raise GribError("only plain latitude/longitude grids are supported")
    columns, rows = struct.unpack(">II", grid[30:38])
    north, west = (_signed(value, 32) / 1e6 for value in struct.unpack(">II", grid[46:54]))
    step_x, step_y = (value / 1e6 for value in struct.unpack(">II", grid[63:71]))
    if grid[71] != 0:
        raise GribError("unexpected scanning order")  # 0: west to east, north to south

    packing = sections[5]
    if struct.unpack(">H", packing[9:11])[0] != 41:
        raise GribError("only PNG-packed grids are supported")
    reference = struct.unpack(">f", packing[11:15])[0]
    binary_scale = _signed(struct.unpack(">H", packing[15:17])[0])
    decimal_scale = _signed(struct.unpack(">H", packing[17:19])[0])
    if sections[6][5] != 255:
        raise GribError("bitmaps are not supported")

    image = Image.open(io.BytesIO(sections[7][5:]))
    if image.size != (columns, rows):
        raise GribError("picture size doesn't match the grid")

    # The box in grid cells. Longitudes in the file run 0..360.
    def column_of(lon: float) -> int:
        return round(((lon % 360) - west) / step_x)

    def row_of(lat: float) -> int:
        return round((north - lat) / step_y)

    left, right = column_of(box["west"]), column_of(box["east"])
    top, bottom = row_of(box["north"]), row_of(box["south"])
    if not (0 <= left <= right < columns and 0 <= top <= bottom < rows):
        raise GribError("New York is outside this grid")
    crop = image.crop((left, top, right + 1, bottom + 1))
    width = right - left + 1
    pixels = list(crop.getdata())
    scale_e, scale_d = 2.0 ** binary_scale, 10.0 ** decimal_scale
    values = [[(reference + pixel * scale_e) / scale_d for pixel in pixels[r * width:(r + 1) * width]]
              for r in range(bottom - top + 1)]
    first_lon = west + left * step_x
    return Grid(
        time=time,
        north=round(north - top * step_y, 4),
        west=round(first_lon - 360 if first_lon > 180 else first_lon, 4),
        step=step_x,
        values=values,
    )
