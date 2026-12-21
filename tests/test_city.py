"""The city tiles: building styles, heights, trees, the canopy file, our tile
encoder, level of detail and the safe build/switch/rollback steps.

Everything runs offline: the downloads are replaced by small made-up pages
shaped like the real Socrata and Overpass answers."""

import gzip
import json

import numpy as np
import pytest
import shapely

from nyc_pulse.city import build, canopy, classify, mvt, sources, tiles, trees
from nyc_pulse.city.classify import Building, style_of

# --- heights and styles --------------------------------------------------------------


def test_height_comes_from_the_roof_then_the_floors_then_a_guess():
    assert classify.height_m(Building(height_ft=100)) == pytest.approx(30.48)
    assert classify.height_m(Building(height_ft=0, floors=5)) == pytest.approx(16)
    assert classify.height_m(Building()) == 8
    assert classify.height_m(Building(feature_code=5110)) == 4  # a garage


def test_pluto_year_wins_and_nonsense_years_are_ignored():
    assert classify.best_year(Building(year=1990, yearbuilt=1931)) == 1931
    assert classify.best_year(Building(year=1990, yearbuilt=0)) == 1990
    assert classify.best_year(Building(year=3000)) is None


@pytest.mark.parametrize(
    ("building", "style"),
    [
        # Skyline: old towers are deco, new ones glass.
        (Building(height_ft=1250, yearbuilt=1931, bldgclass="O4"), "deco"),  # an Empire State
        (Building(height_ft=1300, yearbuilt=2014, bldgclass="O4"), "glass"),
        (Building(height_ft=150, yearbuilt=1970, bldgclass="O3"), "glass"),  # a mid-rise office
        (Building(height_ft=110, yearbuilt=2008, bldgclass="D4"), "glass"),  # a new condo tower
        # Neighborhoods.
        (Building(height_ft=40, yearbuilt=1899, bldgclass="B1"), "brownstone"),  # a Park Slope row house
        (Building(height_ft=55, yearbuilt=1910, bldgclass="C4"), "brownstone"),  # a tenement walk-up
        (Building(height_ft=90, yearbuilt=1928, bldgclass="D1"), "brick"),  # a pre-war elevator building
        (Building(height_ft=70, yearbuilt=1880, bldgclass="K4", histdist="SoHo-Cast Iron Historic District"), "castiron"),
        (Building(height_ft=25, yearbuilt=1955, bldgclass="A1"), "home"),  # a Queens house
        (Building(height_ft=30, yearbuilt=1962, landuse=1), "home"),
        (Building(height_ft=40, yearbuilt=1950, bldgclass="E1", landuse=6), "industrial"),  # a waterfront warehouse
        (Building(height_ft=60, yearbuilt=1930, bldgclass="W1"), "civic"),  # a school
        (Building(height_ft=12, feature_code=5110), "small"),  # a garage
        (Building(height_ft=80, yearbuilt=1975, bldgclass="D3"), "modern"),
    ],
)
def test_style_by_era_and_type(building, style):
    assert style_of(building) == style


def test_style_numbers_only_grow():
    # Tiles store the number, so old tiles must keep meaning the same thing.
    assert classify.STYLES[:10] == ["home", "brownstone", "brick", "castiron", "deco", "glass", "modern",
                                    "industrial", "civic", "small"]
    assert classify.STYLE["plain"] == 10


def test_the_map_knows_the_same_styles():
    from pathlib import Path

    script = (Path(build.__file__).resolve().parents[1] / "web" / "static" / "map" / "city.js").read_text(encoding="utf-8")
    line = next(line for line in script.splitlines() if line.startswith("export const STYLES"))
    assert json.loads(line.split("=", 1)[1].strip().rstrip(";")) == classify.STYLES


def test_new_jersey_heights_from_openstreetmap_tags():
    assert sources.osm_height({"height": "120 m"}) == 120
    assert sources.osm_height({"building:levels": "10"}) == pytest.approx(33.5)
    assert sources.osm_height({"height": "tall"}) == 8


def test_overpass_query_stays_on_the_new_jersey_side():
    query = sources._overpass_query(south=True)
    assert 'way["building"]' in query and "poly:" in query and "out tags geom" in query
    manhattan = shapely.Point(-73.985, 40.75)
    assert not shapely.Polygon(sources.NJ_WATERFRONT).contains(manhattan)
    assert shapely.Polygon(sources.NJ_WATERFRONT).contains(shapely.Point(-74.04, 40.72))  # Jersey City


# --- trees -----------------------------------------------------------------------------


def test_tree_size_and_kind():
    assert [trees.size_of(d) for d in (None, 3, 8, 20, 40)] == [1, 0, 1, 2, 3]
    assert trees.kind_of("Pinus strobus - white pine") == trees.CONE
    assert trees.kind_of("Prunus serrulata 'Kwanzan'") == trees.SMALL
    assert trees.kind_of("Ginkgo biloba") == trees.TALL
    assert trees.kind_of("Quercus palustris - pin oak") == trees.TALL
    assert trees.kind_of("Platanus x acerifolia") == trees.ROUND
    assert trees.kind_of(None) == trees.ROUND


def test_no_tree_crown_is_greyish():
    # Pink mixed into green once made 6% of the trees grey.
    from pathlib import Path

    script = (Path(build.__file__).resolve().parents[1] / "web" / "static" / "map" / "forest.js").read_text(encoding="utf-8")
    for name in ("GREENS", "BLOSSOMS"):
        line = next(line for line in script.splitlines() if line.startswith(f"export const {name} ="))
        colors = json.loads(line.split("=", 1)[1].strip().rstrip(";"))
        assert len(colors) == 3
        for color in colors:
            assert 1 - min(color) / max(color) > 0.2, (name, color)  # saturation
    assert "mix(leaf" not in script


def test_tree_greens_are_fixed_per_place():
    assert trees.green_of(-73.97, 40.78) == trees.green_of(-73.97, 40.78)
    assert {trees.green_of(-73.97 + i * 1e-4, 40.78) for i in range(50)} == {0, 1, 2}


# --- the canopy file ---------------------------------------------------------------------


def test_filler_trees_stand_in_the_same_place_every_time():
    a = canopy.filler_tree(1200, 3400)
    assert a == canopy.filler_tree(1200, 3400)
    cx, cy = canopy.cell_center(1200, 3400)
    x, y = canopy.to_meters(a[0], a[1])
    assert abs(x - cx) <= canopy.JITTER * canopy.SPACING + 1e-6
    assert abs(y - cy) <= canopy.JITTER * canopy.SPACING + 1e-6


def test_canopy_file_round_trip_and_is_repeatable():
    rows = {10: [(5, 3), (20, 1)], 11: [(4, 6)], 40: [(100, 2)]}
    data = canopy.encode(rows)
    assert canopy.decode(data) == rows
    assert canopy.encode(rows) == data  # same input, same bytes (no time stamp in the gzip)
    assert list(canopy.all_cells({3: [(7, 2)]})) == [(7, 3), (8, 3)]
    assert canopy.merge_runs([1, 2, 3, 7, 8, 10]) == [(1, 3), (7, 2), (10, 1)]


def test_the_shipped_canopy_file_reads():
    rows = canopy.decode(build.CANOPY_FILE.read_bytes())
    assert isinstance(rows, dict)


def test_cells_in_row_covers_a_span():
    cells = canopy.cells_in_row(0, 0.0, 9.0 * 10)
    centers = [canopy.cell_center(i, 0)[0] for i in cells]
    assert all(0.0 <= x <= 90.0 for x in centers) and len(centers) >= 9


# --- our vector tile encoder ---------------------------------------------------------------


def test_mvt_round_trip_with_holes_and_properties():
    square = [(0, 0), (100, 0), (100, 100), (0, 100)]
    hole = [(40, 40), (40, 60), (60, 60), (60, 40)]
    layers = {
        "buildings": [mvt.Feature(mvt.POLYGON, [[square, hole]], {"h": 120, "s": 5})],
        "trees": [mvt.Feature(mvt.POINT, [(10, 20)], {"s": 2, "k": 1, "f": 1, "name": "elm", "x": -3, "w": 0.5})],
    }
    decoded = mvt.decode(mvt.encode(layers))
    building = decoded["buildings"][0]
    assert building.properties == {"h": 120, "s": 5}
    outer, inner = building.geometry  # the decoder hands back plain rings
    assert mvt.ring_area(outer) > 0 > mvt.ring_area(inner)  # the spec's winding: outer and holes opposite
    assert decoded["trees"][0].geometry == [(10, 20)]
    assert decoded["trees"][0].properties == {"s": 2, "k": 1, "f": 1, "name": "elm", "x": -3, "w": 0.5}


def test_mvt_drops_rings_that_collapse():
    flat = [(0, 0), (10, 0), (20, 0)]
    assert mvt.decode(mvt.encode({"buildings": [mvt.Feature(mvt.POLYGON, [[flat]], {"h": 1})]})).get("buildings", []) == []


# --- tiles and level of detail -----------------------------------------------------------------


def midtown_box(meters: float, x_offset: float = 0.0):
    mx, my = tiles.mercator(-73.9857, 40.7484)
    half = tiles.meters_to_units(meters) / 2
    dx = tiles.meters_to_units(x_offset)
    return shapely.box(mx + dx - half, my - half, mx + dx + half, my + half)


def test_tiles_cover_their_shapes_and_line_up():
    box = midtown_box(50)
    (x, y), = tiles.tiles_in(box.bounds, 15)
    x0, y0, x1, y1 = tiles.tile_box(15, x, y)
    assert x0 <= box.bounds[0] and box.bounds[2] <= x1
    assert (x >> 3, y >> 3) in set(tiles.tiles_in(box.bounds, 12))


def test_building_features_in_tile_units():
    box = midtown_box(50)
    (x, y), = tiles.tiles_in(box.bounds, 15)
    feature, = tiles.building_features([(box, 381.4, classify.STYLE["deco"])], 15, x, y)
    assert feature.properties == {"h": 381, "s": classify.STYLE["deco"]}
    ring = feature.geometry[0][0]
    assert all(-tiles.BUFFER <= px <= tiles.EXTENT + tiles.BUFFER for px, _ in ring)
    # 50 m at zoom 15 is a few hundred tile units wide.
    assert 200 < max(px for px, _ in ring) - min(px for px, _ in ring) < 400


def test_small_buildings_are_left_out_zoomed_out():
    shed = midtown_box(3)
    (x, y), = tiles.tiles_in(shed.bounds, 14)
    assert tiles.building_features([(shed, 3, 0)], 14, x, y, tiles.MIN_BUILDING_AREA_Z14) == []


def test_massing_merges_a_block_per_height_band():
    row = [(midtown_box(20, i * 20), 15 + i, classify.STYLE["brick"], 7) for i in range(4)]
    tower = (midtown_box(30, 200), 250, classify.STYLE["glass"], 7)
    shed = (midtown_box(5, 400), 3, classify.STYLE["small"], 7)
    other_block = (midtown_box(20, 600), 16, classify.STYLE["home"], 8)
    pieces = tiles.massing(row + [tower, shed, other_block])
    assert len(pieces) == 3  # the row, the tower, the other block; the shed is gone
    row_piece = next(p for p in pieces if p[2] == classify.STYLE["brick"])
    assert row_piece[0].geom_type == "Polygon"  # four touching buildings became one shape
    assert row_piece[1] == pytest.approx(16.5)


def test_trees_are_thinned_zoomed_out_and_complete_up_close():
    mx, my = tiles.mercator(-73.9654, 40.7829)  # the Great Lawn
    step = tiles.meters_to_units(2.0)
    rows = np.array([(mx + i * step, my, 1 + (i % 3), 0, i % 3, i % 2) for i in range(30)])
    (x15, y15), = tiles.tiles_in((mx, my, mx, my), 15)
    close = tiles.tree_features(rows, 15, x15, y15)
    far = tiles.tree_features(rows, 13, x15 >> 2, y15 >> 2)
    assert len(close) == 30 and {"s", "k", "g"} <= set(close[0].properties)
    assert sum("f" in f.properties for f in close) == 15
    assert 1 <= len(far) < 10 and set(far[0].properties) == {"s"}
    assert max(f.properties["s"] for f in far) == 3  # the biggest tree speaks for its cell


# --- the build, with made-up downloads ---------------------------------------------------------


def square_geojson(lon, lat, size=0.0004):
    return {"type": "MultiPolygon", "coordinates": [[[[lon, lat], [lon + size, lat], [lon + size, lat + size],
                                                     [lon, lat + size], [lon, lat]]]]}


@pytest.fixture
def fake_sources(monkeypatch, tmp_path):
    def rows(dataset, select, where=None, geojson=False, session=None):
        if dataset == sources.PLUTO:
            yield [{"bbl": "1008350041.00000000", "bldgclass": "O4", "landuse": "5", "numfloors": "102",
                    "yearbuilt": "1931", "histdist": None}]
        elif dataset == sources.FOOTPRINTS:
            yield [
                {"geometry": square_geojson(-73.9860, 40.7482, 0.0006),  # big enough for zoom 10
                 "properties": {"height_roof": "1250", "construction_year": "1931", "feature_code": "2100",
                                "mappluto_bbl": "1008350041", "base_bbl": "1008350041"}},
                {"geometry": square_geojson(-73.9850, 40.7490, 0.0001),
                 "properties": {"height_roof": "35", "construction_year": "1900", "feature_code": "2100"}},
                {"geometry": None, "properties": {}},
            ]
        elif dataset == sources.TREES:
            yield [{"location": {"type": "Point", "coordinates": [-73.9855, 40.7486]}, "dbh": "14",
                    "genusspecies": "Gleditsia triacanthos"}, {"location": None}]

    monkeypatch.setattr(sources, "rows", rows)
    monkeypatch.setattr(sources, "nj_buildings", lambda: iter([[
        {"tags": {"building": "yes", "height": "60"},
         "geometry": [{"lon": -74.04, "lat": 40.72}, {"lon": -74.0395, "lat": 40.72},
                      {"lon": -74.0395, "lat": 40.7205}, {"lon": -74.04, "lat": 40.72}]}]]))
    canopy_file = tmp_path / "canopy.bin"
    i, j = 0, 0
    x, y = canopy.to_meters(-73.9845, 40.7480)
    j = round(y / canopy.ROW_HEIGHT)
    i = round(x / canopy.SPACING)
    canopy_file.write_bytes(canopy.encode({j: [(i, 3)]}))
    return canopy_file


AREA = (-73.99, 40.745, -73.98, 40.752)


def test_a_test_build_writes_tiles_and_switches(fake_sources, tmp_path):
    out = tmp_path / "tiles"
    info = build.build(out, AREA, canopy_file=fake_sources, min_free_gb=0)
    assert info["buildings"] == 2 and info["trees"] == 4  # one street tree, three filler trees
    assert build.current_version(out) == info["version"]
    assert json.loads((out / "current.json").read_text())["maxzoom"] == 15
    assert not list(out.glob("*.partial")) and not (out / "_work").exists()
    tile = next((out / info["version"] / "15").rglob("*.pbf"))
    layers = mvt.decode(gzip.decompress(tile.read_bytes()))
    assert max(f.properties["h"] for f in layers["buildings"]) == 381
    assert {f.properties.get("f") for f in layers["trees"]} == {None, 1}
    for z in range(10, 16):
        assert info["tiles"].get(z), z


def test_a_full_build_must_pass_its_checks(fake_sources, tmp_path, monkeypatch):
    monkeypatch.setattr(build, "MIN_TILES_FULL", 10_000)
    out = tmp_path / "tiles"
    with pytest.raises(build.BuildError, match="only"):
        build.build(out, None, canopy_file=fake_sources, min_free_gb=0)
    assert build.current_version(out) is None  # nothing switched
    assert build.versions(out) == [] and not list(out.glob("*.partial"))


def test_new_jersey_survives_a_day_without_overpass(fake_sources, tmp_path, monkeypatch):
    import requests

    first = build.nj_shapes(tmp_path)
    assert first[0][0] == 60 and first[0][1][0] == [-74.04, 40.72]

    def down():
        raise requests.HTTPError("HTTP 504")
        yield

    monkeypatch.setattr(sources, "nj_buildings", down)
    assert build.nj_shapes(tmp_path) == first  # the last good download
    with pytest.raises(build.BuildError, match="no earlier copy"):
        build.nj_shapes(tmp_path / "new-server")


def test_low_disk_stops_before_downloading(tmp_path, monkeypatch):
    monkeypatch.setattr(sources, "rows", lambda *a, **k: pytest.fail("downloaded anyway"))
    with pytest.raises(build.BuildError, match="free"):
        build.build(tmp_path, AREA, min_free_gb=10**9)
    assert build.main(["--out", str(tmp_path), "--area=" + ",".join(map(str, AREA)), "--min-free-gb", "1e9"]) == 2


def test_keeps_the_previous_version_for_rollback(fake_sources, tmp_path):
    out = tmp_path / "tiles"
    for version in ("20260101-000000", "20260201-000000", "20260301-000000"):
        (out / version).mkdir(parents=True)
        (out / version / "info.json").write_text(json.dumps({"version": version}))
    build.switch_to(out, "20260301-000000")
    (out / "20260401-000000.partial").mkdir()
    build.prune(out, keep=2)
    assert build.versions(out) == ["20260201-000000", "20260301-000000"]
    assert not (out / "20260401-000000.partial").exists()
    assert build.main(["--out", str(out), "--use", "20260201-000000"]) == 0
    assert build.current_version(out) == "20260201-000000"
    assert build.main(["--out", str(out), "--use", "19990101-000000"]) == 2
    assert build.current_version(out) == "20260201-000000"


# --- serving ----------------------------------------------------------------------------------


@pytest.fixture
def city_client(make_app, tmp_path):
    app = make_app()
    app.config["CITY_TILES_DIR"] = tmp_path
    return app.test_client()


def test_city_info_and_tiles(city_client, tmp_path):
    assert city_client.get("/api/map/city").status_code == 404  # nothing built yet
    version = "20261221-120000"
    (tmp_path / version / "15" / "9650").mkdir(parents=True)
    (tmp_path / version / "15" / "9650" / "12320.pbf").write_bytes(gzip.compress(b"tile"))
    (tmp_path / "current.json").write_text(json.dumps({"version": version, "minzoom": 10, "maxzoom": 15,
                                                       "bounds": [-74.3, 40.4, -73.7, 40.9]}))
    info = city_client.get("/api/map/city")
    assert info.json["tiles"] == [f"/tiles/{version}/{{z}}/{{x}}/{{y}}.pbf"]
    assert "max-age=300" in info.headers["Cache-Control"]

    tile = city_client.get(f"/tiles/{version}/15/9650/12320.pbf")
    assert tile.status_code == 200 and tile.headers["Content-Encoding"] == "gzip"
    assert gzip.decompress(tile.data) == b"tile"
    assert "immutable" in tile.headers["Cache-Control"]

    empty = city_client.get(f"/tiles/{version}/15/9650/99.pbf")  # open water: an empty tile, no 404
    assert empty.status_code == 200 and empty.data == b""
    for bad in ("/tiles/../15/1/1.pbf", "/tiles/2026/15/1/1.pbf", f"/tiles/{version}/15/99999/1.pbf",
                "/tiles/20990101-000000/15/1/1.pbf"):
        assert city_client.get(bad).status_code == 404, bad
