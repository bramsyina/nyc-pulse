"""Join the map's two worlds into one picture: underground on the left, street level on the right.

Makes two files:
    docs/screens/two-worlds.jpg          for the README
    nyc_pulse/web/static/share.jpg       with our name on it: what LinkedIn and other apps
                                         show when someone shares a link to the site

It starts from two screenshots of the same spot, seen from the same angle, 1200 x 630:
docs/screens/share/underground.jpg and street.jpg. To retake them, open the map with ?dev,
make the window 1200 x 630 and run this in the browser's console in both worlds:

    nycMap.jumpTo({ center: [-73.9905, 40.7345], zoom: 14.1, pitch: 62, bearing: 18 })

Run:  python scripts/build_share_image.py
"""

from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parents[1]
SHOTS = ROOT / "docs" / "screens"
STATIC = ROOT / "nyc_pulse" / "web" / "static"
WIDTH, HEIGHT = 1200, 630  # the size LinkedIn asks for
CUT = [(690, 0), (510, HEIGHT)]  # where the worlds meet, top and bottom
README_ROWS = (100, 550)  # the README gets a flatter piece, so its top fits on one screen
AMBER = (255, 178, 46)
CREAM = (255, 226, 170)


def font(name: str, size: int, weight: int) -> ImageFont.FreeTypeFont:
    """One of our own open fonts, at this weight."""
    result = ImageFont.truetype(STATIC / "fonts" / name, size)
    axes = result.get_variation_axes()
    is_weight = [axis["name"] in (b"Weight", "Weight") for axis in axes]
    result.set_variation_by_axes([weight if w else axis["default"] for w, axis in zip(is_weight, axes)])
    return result


def two_worlds() -> Image.Image:
    under, street = (Image.open(SHOTS / "share" / f"{name}.jpg").convert("RGB") for name in ("underground", "street"))
    left = Image.new("L", (WIDTH * 4, HEIGHT * 4), 0)  # drawn big and scaled down, for a smooth edge
    ImageDraw.Draw(left).polygon([(0, 0), (CUT[0][0] * 4, 0), (CUT[1][0] * 4, HEIGHT * 4), (0, HEIGHT * 4)], fill=255)
    image = Image.composite(under, street, left.resize((WIDTH, HEIGHT), Image.LANCZOS))
    glow = Image.new("L", (WIDTH, HEIGHT), 0)
    ImageDraw.Draw(glow).line(CUT, fill=230, width=9)
    image.paste(AMBER, mask=glow.filter(ImageFilter.GaussianBlur(7)))
    ImageDraw.Draw(image).line(CUT, fill=(255, 244, 214), width=3)
    return image


def with_credit(image: Image.Image) -> Image.Image:
    """The map's own credit line isn't in the screenshots, so it goes here."""
    small, text = font("Nunito-Variable.ttf", 15, 700), "Map data © OpenStreetMap contributors"
    pen = ImageDraw.Draw(image, "RGBA")
    x = WIDTH - pen.textlength(text, small) - 14
    pen.rounded_rectangle((x - 9, image.height - 32, WIDTH - 6, image.height - 7), 9, fill=(255, 255, 255, 215))
    pen.text((x, image.height - 30), text, fill=(20, 70, 84), font=small)
    return image


def with_name(image: Image.Image) -> Image.Image:
    """Darken the lower left, so the name is easy to read on a small phone too."""
    shade = Image.new("L", (WIDTH, HEIGHT), 0)
    ImageDraw.Draw(shade).polygon([(0, 330), (600, 330), (CUT[1][0], HEIGHT), (0, HEIGHT)], fill=235)
    inside = Image.new("L", (WIDTH, HEIGHT), 0)
    ImageDraw.Draw(inside).polygon([(0, 0), CUT[0], CUT[1], (0, HEIGHT)], fill=255)
    soft = shade.filter(ImageFilter.GaussianBlur(45))
    image.paste((5, 6, 8), mask=Image.composite(soft, Image.new("L", soft.size, 0), inside))
    pen = ImageDraw.Draw(image)
    pen.text((38, 418), "NYC PULSE", fill=AMBER, font=font("Doto-Variable.ttf", 88, 900))
    pen.text((42, 524), "New York, moving, right now", fill=CREAM, font=font("Nunito-Variable.ttf", 31, 700))
    return image


if __name__ == "__main__":
    picture = two_worlds()
    flat = picture.crop((0, README_ROWS[0], WIDTH, README_ROWS[1]))
    with_credit(flat).save(SHOTS / "two-worlds.jpg", quality=88, optimize=True, progressive=True)
    with_credit(with_name(picture)).save(STATIC / "share.jpg", quality=86, optimize=True, progressive=True)
    for path in (SHOTS / "two-worlds.jpg", STATIC / "share.jpg"):
        print(path.relative_to(ROOT), f"{path.stat().st_size / 1024:.0f} KB")
