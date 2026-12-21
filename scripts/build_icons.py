"""Draw NYC Pulse's own app icons (no outside artwork, no anyone's logo).

The design joins the two worlds of the map: an amber dot-matrix pulse line,
like the underground LED board, and a small glossy aqua bubble for street
level, on night black.

Writes into nyc_pulse/web/static/icons/:
    icon-192.png, icon-512.png          "any" icons for the manifest
    icon-maskable-512.png               Android's adaptive icon: the art sits in
                                        the safe circle, the background bleeds
    apple-touch-icon.png (180 x 180)    iPhone home screen (iOS rounds the corners)
    favicon-32.png, favicon.ico         browser tabs

Run:  python scripts/build_icons.py
Needs Pillow (already in requirements.txt).
"""

from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter

OUT = Path(__file__).resolve().parents[1] / "nyc_pulse" / "web" / "static" / "icons"
SIZE = 1024  # drawn big, scaled down sharply

NIGHT_TOP = (16, 19, 28)
NIGHT_BOTTOM = (5, 6, 8)
AMBER = (255, 178, 46)
AQUA_LIGHT = (150, 236, 255)
AQUA_DEEP = (18, 150, 208)

# The pulse: flat, a sharp beat up and down, flat again (x, y from 0 to 1).
PULSE = [(0.06, 0.58), (0.34, 0.58), (0.43, 0.34), (0.53, 0.80), (0.62, 0.50), (0.67, 0.58), (0.94, 0.58)]


def background(size: int) -> Image.Image:
    """A soft night gradient, a little lighter at the top."""
    image = Image.new("RGB", (size, size))
    draw = ImageDraw.Draw(image)
    for y in range(size):
        t = y / (size - 1)
        color = tuple(round(a + (b - a) * t) for a, b in zip(NIGHT_TOP, NIGHT_BOTTOM))
        draw.line([(0, y), (size, y)], fill=color)
    return image


def points_along(path, spacing):
    """Evenly spaced points along a polyline (the LED dots)."""
    points = []
    carry = 0.0
    for (x1, y1), (x2, y2) in zip(path, path[1:]):
        length = ((x2 - x1) ** 2 + (y2 - y1) ** 2) ** 0.5
        distance = carry
        while distance <= length:
            f = distance / length
            points.append((x1 + (x2 - x1) * f, y1 + (y2 - y1) * f))
            distance += spacing
        carry = distance - length
    points.append(path[-1])
    return points


def art(scale: float, simple: bool) -> Image.Image:
    """The picture on a transparent layer. scale < 1 shrinks it toward the
    middle (for the maskable icon's safe zone); simple: bolder, for 32 px."""
    layer = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))

    def at(x, y):
        return (SIZE / 2 + (x - 0.5) * SIZE * scale, SIZE / 2 + (y - 0.5) * SIZE * scale)

    # A faint LED panel behind everything (left out at tab size: it'd be noise).
    if not simple:
        panel = ImageDraw.Draw(layer)
        step = 0.045
        r = SIZE * scale * 0.0065
        y = 0.12
        while y < 0.9:
            x = 0.08
            while x < 0.93:
                cx, cy = at(x, y)
                panel.ellipse([cx - r, cy - r, cx + r, cy + r], fill=(58, 42, 14, 255))
                x += step
            y += step

    # The pulse, as LED dots with a warm glow.
    dots = points_along(PULSE, 0.052 if simple else 0.038)
    radius = SIZE * scale * (0.034 if simple else 0.019)
    glow = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    glow_draw = ImageDraw.Draw(glow)
    for x, y in dots:
        cx, cy = at(x, y)
        g = radius * 2.6
        glow_draw.ellipse([cx - g, cy - g, cx + g, cy + g], fill=AMBER + (150,))
    glow = glow.filter(ImageFilter.GaussianBlur(SIZE * scale * 0.03))
    layer = Image.alpha_composite(layer, glow)
    draw = ImageDraw.Draw(layer)
    for x, y in dots:
        cx, cy = at(x, y)
        draw.ellipse([cx - radius, cy - radius, cx + radius, cy + radius], fill=AMBER + (255,))
        if not simple:  # a hot white center makes each dot look lit
            c = radius * 0.45
            draw.ellipse([cx - c, cy - c, cx + c, cy + c], fill=(255, 236, 196, 255))

    # The glossy bubble: a deep aqua sphere, light at the top, white shine and rim.
    bx, by = at(0.75, 0.27)
    br = SIZE * scale * (0.15 if simple else 0.12)
    bubble = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    bubble_draw = ImageDraw.Draw(bubble)
    rings = 60
    for i in range(rings):
        t = i / (rings - 1)
        r = br * (1 - t)
        color = tuple(round(a + (b - a) * t) for a, b in zip(AQUA_DEEP, AQUA_LIGHT))
        offset = br * 0.28 * t  # the light center sits a little up and left
        bubble_draw.ellipse([bx - offset - r, by - offset - r, bx - offset + r, by - offset + r], fill=color + (255,))
    # Keep the shading inside the sphere's outline.
    mask = Image.new("L", (SIZE, SIZE), 0)
    ImageDraw.Draw(mask).ellipse([bx - br, by - br, bx + br, by + br], fill=255)
    bubble.putalpha(ImageChops.multiply(bubble.getchannel("A"), mask))
    shine = ImageDraw.Draw(bubble)
    shine.ellipse([bx - br * 0.62, by - br * 0.72, bx + br * 0.05, by - br * 0.22], fill=(255, 255, 255, 215))
    shine.ellipse([bx - br, by - br, bx + br, by + br], outline=(235, 252, 255, 255), width=max(2, round(br * 0.07)))
    halo = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    ImageDraw.Draw(halo).ellipse([bx - br * 1.35, by - br * 1.35, bx + br * 1.35, by + br * 1.35], fill=AQUA_LIGHT + (90,))
    halo = halo.filter(ImageFilter.GaussianBlur(br * 0.3))
    layer = Image.alpha_composite(layer, halo)
    return Image.alpha_composite(layer, bubble)


def icon(scale: float = 0.86, simple: bool = False) -> Image.Image:
    image = background(SIZE).convert("RGBA")
    return Image.alpha_composite(image, art(scale, simple)).convert("RGB")


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    full = icon()
    for size, name in ((512, "icon-512.png"), (192, "icon-192.png"), (180, "apple-touch-icon.png")):
        full.resize((size, size), Image.LANCZOS).save(OUT / name, optimize=True)
    # Maskable: Android may cut the icon to a circle of 80% of its width.
    icon(scale=0.66).resize((512, 512), Image.LANCZOS).save(OUT / "icon-maskable-512.png", optimize=True)
    small = icon(scale=0.98, simple=True)
    small.resize((32, 32), Image.LANCZOS).save(OUT / "favicon-32.png", optimize=True)
    small.save(OUT / "favicon.ico", sizes=[(16, 16), (32, 32), (48, 48)])
    for path in sorted(OUT.iterdir()):
        print(f"{path.name:24} {path.stat().st_size:>7} bytes")


if __name__ == "__main__":
    main()
