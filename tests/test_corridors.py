"""The 50 priority corridors: does our file say what the plan says?"""

from datetime import date

from nyc_pulse.buses.corridors import all_corridors, corridor, project_status
from nyc_pulse.buses.paths import Path


def test_all_50_corridors_are_there_in_order_with_a_line():
    assert [c["id"] for c in all_corridors()] == list(range(1, 51))
    for c in all_corridors():
        assert c["lines"], c["name"]
        assert all(Path(line).meters > 100 for line in c["lines"]), c["name"]


def test_lines_stay_in_the_city():
    for c in all_corridors():
        for line in c["lines"]:
            assert all(-74.26 < lon < -73.70 and 40.49 < lat < 40.92 for lon, lat in line), c["name"]


def test_28_projects_and_5_rapid_corridors_like_the_plan():
    assert sum(c["ongoing"] for c in all_corridors()) == 28
    assert [c["id"] for c in all_corridors() if c["rapid"]] == [9, 23, 39, 40, 42]
    assert project_status(corridor(3)) == "one of the 28 ongoing projects"
    assert project_status(corridor(1)) == "no project announced yet"


def test_finished_work_always_has_an_official_page_and_a_date():
    finished = [c for c in all_corridors() if c["finished"]]
    assert [c["id"] for c in finished] == [3, 5, 14, 19, 21, 39]
    for c in finished:
        assert c["ongoing"] and c["finished"]["url"].startswith("https://www.nyc.gov/")
        assert date.fromisoformat(c["finished"]["date"]) <= date(2026, 12, 23)


def test_ends_we_read_from_the_map_are_marked():
    assert {c["ends"] for c in all_corridors()} == {"plan", "map"}
    assert all(corridor(n)["ends"] == "map" for n in (1, 2, 4, 6, 11, 16, 23, 28, 41, 50))
    assert corridor(51) is None
