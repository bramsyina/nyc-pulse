"""What LinkedIn and others see when someone shares a link: a title, a text and our own picture."""

import re
from pathlib import Path

import pytest
from PIL import Image

STATIC = Path(__file__).resolve().parents[1] / "nyc_pulse" / "web" / "static"


def tags(html: str) -> dict[str, str]:
    return dict(re.findall(r'<meta (?:property|name)="((?:og|twitter):[^"]+)" content="([^"]*)">', html))


@pytest.mark.parametrize("path", ["/", "/about", "/board", "/corridors", "/corridors/39", "/corridors/method"])
def test_every_page_has_a_complete_preview(make_app, path):
    found = tags(make_app().test_client().get(path).text)
    assert found["og:url"] == f"https://nycpulse.dev{path}"
    assert found["og:image"] == "https://nycpulse.dev/static/share.jpg"
    assert "NYC Pulse" in found["og:title"] and len(found["og:title"]) <= 70
    assert 30 <= len(found["og:description"]) <= 160
    assert found["twitter:card"] == "summary_large_image"


def test_the_address_never_comes_from_the_visitor(make_app):
    """A made-up Host header must not end up in the preview of our own site."""
    found = tags(make_app().test_client().get("/", headers={"Host": "evil.example"}).text)
    assert all("evil" not in value for value in found.values())


def test_the_picture_is_the_size_linkedin_wants_and_not_part_of_the_app(make_app):
    with Image.open(STATIC / "share.jpg") as image:
        assert image.size == (1200, 630) and image.format == "JPEG"
    assert (STATIC / "share.jpg").stat().st_size < 400_000
    assert "share.jpg" not in make_app().test_client().get("/sw.js").text  # visitors don't download it
