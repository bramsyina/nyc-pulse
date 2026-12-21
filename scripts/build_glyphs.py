"""Build the map's label glyphs from our own open-licensed fonts.

MapLibre draws map labels from "glyph" files: for every character a small
24 px picture that stores, per pixel, how far it is from the letter's outline
(a signed distance field, SDF). That lets one picture stay sharp at any size.
OpenFreeMap's font server only has its own fonts, so we make ours here:
Doto (the dot-matrix board font) and Nunito (the street-level font), both
SIL Open Font License, see nyc_pulse/web/static/fonts/.

The results are committed in nyc_pulse/web/static/map/glyphs/. Only run this
again when a font or the character list changes. It needs a few extra
packages that the site itself doesn't:

    pip install pillow numpy fonttools
    python scripts/build_glyphs.py
"""

from pathlib import Path

import numpy as np
from fontTools.ttLib import TTFont
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
FONTS = ROOT / "nyc_pulse" / "web" / "static" / "fonts"
OUT = ROOT / "nyc_pulse" / "web" / "static" / "map" / "glyphs"

# Font stack name -> (font file, variation axis values)
STACKS = {
    "Doto Bold": ("Doto-Variable.ttf", {"Weight": 800, "Roundness": 100}),
    "Nunito SemiBold": ("Nunito-Variable.ttf", {"Weight": 600}),
    "Nunito ExtraBold": ("Nunito-Variable.ttf", {"Weight": 800}),
}
# Basic Latin + Latin-1, Latin Extended-A, and general punctuation (dashes, quotes).
RANGES = [(0, 255), (256, 511), (8192, 8447)]

SIZE = 24  # MapLibre's glyph size ("one em")
BUFFER = 3  # empty border around each glyph, as MapLibre expects
RADIUS = 8  # distances beyond this many pixels are cut off
CUTOFF = 0.25  # where the outline sits in the 0..255 range (at 191)
SCALE = 8  # render this much larger first, for accurate distances


def load_font(file: str, axes: dict, size: int) -> ImageFont.FreeTypeFont:
    font = ImageFont.truetype(str(FONTS / file), size)
    names = [axis["name"].decode() if isinstance(axis["name"], bytes) else axis["name"]
             for axis in font.get_variation_axes()]
    font.set_variation_by_axes([axes.get(name, 400) for name in names])
    return font


def sdf_bitmap(char: str, big: ImageFont.FreeTypeFont, left: int, top: int, width: int, height: int) -> bytes:
    """The distance picture for one character, (width + 2*BUFFER) x (height + 2*BUFFER) bytes."""
    w, h = width + 2 * BUFFER, height + 2 * BUFFER
    image = Image.new("L", (w * SCALE, h * SCALE), 0)
    # Place the glyph so its box starts BUFFER pixels in from the corner.
    ImageDraw.Draw(image).text(((BUFFER - left) * SCALE, (BUFFER - top) * SCALE), char, font=big, anchor="ls", fill=255)
    inside = np.asarray(image) > 127

    # Outline pixels: inside pixels with an outside neighbour (and the reverse).
    padded = np.pad(inside, 1, constant_values=False)
    neighbours_outside = ~padded[:-2, 1:-1] | ~padded[2:, 1:-1] | ~padded[1:-1, :-2] | ~padded[1:-1, 2:]
    edge_y, edge_x = np.nonzero(inside & neighbours_outside)
    if len(edge_x) == 0:
        return bytes(w * h)
    edges = np.stack([edge_x + 0.5, edge_y + 0.5], axis=1) / SCALE

    # Distance from every output pixel centre to the nearest outline point.
    ys, xs = np.mgrid[0:h, 0:w]
    centres = np.stack([xs.ravel() + 0.5, ys.ravel() + 0.5], axis=1)
    nearest = np.full(len(centres), np.inf)
    for start in range(0, len(edges), 2048):  # in chunks, to keep memory small
        chunk = edges[start : start + 2048]
        distance = np.sqrt(((centres[:, None, :] - chunk[None, :, :]) ** 2).sum(axis=2)).min(axis=1)
        nearest = np.minimum(nearest, distance)

    sample_y = np.clip((centres[:, 1] * SCALE).astype(int), 0, h * SCALE - 1)
    sample_x = np.clip((centres[:, 0] * SCALE).astype(int), 0, w * SCALE - 1)
    signed = np.where(inside[sample_y, sample_x], -nearest, nearest)  # negative inside
    values = np.clip(np.round(255 - 255 * (signed / RADIUS + CUTOFF)), 0, 255)
    return values.astype(np.uint8).tobytes()


# --- the protobuf format MapLibre reads (written by hand; it's tiny) ---------


def varint(value: int) -> bytes:
    out = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        out.append(byte | (0x80 if value else 0))
        if not value:
            return bytes(out)


def zigzag(value: int) -> int:
    return (value << 1) ^ (value >> 31)


def field(number: int, value) -> bytes:
    if isinstance(value, (bytes, str)):
        data = value.encode() if isinstance(value, str) else value
        return varint(number << 3 | 2) + varint(len(data)) + data
    return varint(number << 3) + varint(value)


def glyph_message(code: int, bitmap: bytes, width: int, height: int, left: int, top: int, advance: int) -> bytes:
    body = field(1, code)
    if bitmap:
        body += field(2, bitmap)
    body += field(3, width) + field(4, height) + field(5, zigzag(left)) + field(6, zigzag(top)) + field(7, advance)
    return body


def build_range(name: str, file: str, axes: dict, start: int, end: int, cmap: set) -> bytes:
    small = load_font(file, axes, SIZE)
    big = load_font(file, axes, SIZE * SCALE)
    glyphs = b""
    for code in range(start, end + 1):
        if code not in cmap:
            continue
        char = chr(code)
        advance = round(small.getlength(char))
        box = small.getbbox(char, anchor="ls")  # relative to the baseline; top is negative
        left, top, width, height = box[0], box[1], box[2] - box[0], box[3] - box[1]
        if width <= 0 or height <= 0:  # a space: no picture, just an advance
            glyphs += field(3, glyph_message(code, b"", 0, 0, 0, -26, advance))
            continue
        bitmap = sdf_bitmap(char, big, left, top, width, height)
        # MapLibre's "top" counts from about one em above the baseline.
        glyphs += field(3, glyph_message(code, bitmap, width, height, left, -top - 26, advance))
    stack = field(1, name) + field(2, f"{start}-{end}") + glyphs
    return field(1, stack)


def main() -> None:
    for name, (file, axes) in STACKS.items():
        cmap = set(TTFont(FONTS / file).getBestCmap())
        folder = OUT / name
        folder.mkdir(parents=True, exist_ok=True)
        for start, end in RANGES:
            data = build_range(name, file, axes, start, end, cmap)
            (folder / f"{start}-{end}.pbf").write_bytes(data)
            print(f"{name} {start}-{end}: {len(data) // 1024} KB")


if __name__ == "__main__":
    main()
