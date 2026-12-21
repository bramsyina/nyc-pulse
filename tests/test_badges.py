"""Our line badges are rounded squares, everywhere.

Round colored bullets with a letter are the MTA's own design (it needs a
license, see CLAUDE.md). These tests fail if one comes back: on the board, the
line pages, the map, or in any of our stylesheets or scripts.
"""

import re
from pathlib import Path

import pytest

STATIC = Path(__file__).resolve().parent.parent / "nyc_pulse" / "web" / "static"
SHARED = STATIC / "badges.css"

# Our own stylesheets and scripts (not the vendored MapLibre).
OUR_CSS = [p for p in STATIC.rglob("*.css") if "vendor" not in p.parts]
OUR_JS = [p for p in STATIC.rglob("*.js") if "vendor" not in p.parts]


def css_rules(text: str) -> list[tuple[str, str]]:
    """(selector, declarations) for every innermost rule, @media included."""
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    return [(m.group(1).strip(), m.group(2)) for m in re.finditer(r"([^{}]+)\{([^{}]*)\}", text)]


def test_the_shared_badge_is_a_rounded_square():
    rules = dict(css_rules(SHARED.read_text(encoding="utf-8")))
    radius = re.search(r"border-radius:\s*([^;]+);", rules[".badge"]).group(1).strip()
    assert radius == "20%"  # corners, not a circle (a circle would be 50%)


@pytest.mark.parametrize("path", OUR_CSS, ids=lambda p: p.relative_to(STATIC).as_posix())
def test_only_the_shared_stylesheet_shapes_badges(path):
    """Other stylesheets may size a badge, but never change its shape."""
    for selector, body in css_rules(path.read_text(encoding="utf-8")):
        if "badge" not in selector:
            continue
        if path != SHARED:
            assert "border-radius" not in body and "clip-path" not in body, f"{path.name}: {selector}"
        assert not re.search(r"border-radius:\s*(50%|100%|9{3,}px)", body), f"{path.name}: {selector}"


@pytest.mark.parametrize("path", OUR_JS, ids=lambda p: p.relative_to(STATIC).as_posix())
def test_scripts_dont_reshape_badges(path):
    code = path.read_text(encoding="utf-8")
    assert "borderRadius" not in code and "border-radius" not in code, path.name


def test_line_colors_only_color(client):
    css = client.get("/line-colors.css").get_data(as_text=True)
    assert ".line-A {" in css and "radius" not in css


@pytest.fixture
def client(make_app):
    return make_app().test_client()


@pytest.mark.parametrize("path", ["/", "/board", "/lines/A", "/does-not-exist"])
def test_every_page_loads_the_shared_badges(client, path):
    html = client.get(path).get_data(as_text=True)
    assert "/static/badges.css" in html
