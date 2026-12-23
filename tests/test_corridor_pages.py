"""The corridor pages, the CSV and the map's corridor data: honest words, and never a number without enough data."""

import csv
import io
import re
from datetime import datetime, timedelta, timezone

import pytest

from nyc_pulse.buses.corridors import all_corridors, official_speeds
from nyc_pulse.db import CorridorMonth, CorridorSpeed, SourceData
from nyc_pulse.web import corridor_data
from nyc_pulse.web.corridor_data import percent

NOW = datetime(2026, 12, 23, 17, 40, tzinfo=timezone.utc)  # 12:40 PM in New York
SPEEDS = official_speeds()["corridors"]
WITHOUT = [n for n, c in SPEEDS.items() if c["state"] != "ok"]


@pytest.fixture
def client(make_app):
    return make_app(NOW).test_client()


def save_own(session_factory, meters, seconds, live_minutes_ago=0):
    with session_factory() as session:
        moment = NOW - timedelta(minutes=live_minutes_ago)
        session.add(SourceData(name="bus_live", data_time=moment, fetched_at=moment))
        session.add(CorridorSpeed(corridor=39, hour_start=NOW.replace(minute=0), meters=meters, seconds=seconds, steps=50))
        session.commit()


def test_the_list_shows_all_50_and_says_what_the_plan_does_not(client):
    page = client.get("/corridors").text
    assert page.count('class="corridor"') == 50
    assert "The plan names no starting speed and no deadline" in page
    assert "That is our own choice" in page
    assert page.count("ends read from the map, approximate") == sum(c["ends"] == "map" for c in all_corridors())


@pytest.mark.parametrize("sort", ["number", "name", "borough", "up", "down", "slow", "data", "<script>"])
def test_every_sort_keeps_all_50(client, sort):
    page = client.get("/corridors", query_string={"sort": sort})
    assert page.status_code == 200 and page.text.count('class="corridor"') == 50
    assert "<script>alert" not in page.text


def test_sorted_by_biggest_drop_ends_with_the_ones_without_a_number(client):
    numbers = [int(n) for n in re.findall(r'class="corridor-number">(\d+)<', client.get("/corridors?sort=down").text)]
    changes = [corridor_data._change(SPEEDS[str(n)]) for n in numbers if str(n) not in WITHOUT]
    assert changes == sorted(changes)
    assert {str(n) for n in numbers[-len(WITHOUT):]} == set(WITHOUT)


def test_no_number_without_enough_data(client):
    assert WITHOUT
    for number in WITHOUT:
        page = client.get(f"/corridors/{number}").text
        official = page.split('id="official"')[1].split("</section>")[0]
        assert "So we show no number." in official and "mph" not in official
        assert ("NO OFFICIAL SPEED DATA" if SPEEDS[number]["state"] == "no data" else "TOO EARLY TO TELL") in official
        assert "MONTH BY MONTH" not in page


def test_marcy_av_and_avenue_j_have_no_official_speed_data(client):
    assert all("NO OFFICIAL SPEED DATA" in client.get(f"/corridors/{n}").text for n in (36, 45))


def test_a_corridor_page_shows_context_goal_and_data_and_no_cause(client):
    page = client.get("/corridors/32").text
    for text in ("Other local bus streets in Queens", "This corridor before the plan", "20% faster would be", "How much data", "Newest official data", "never a cause"):
        assert text in page
    for word in ("thanks to", "because of the", "success", "failed", "disappoint", "improved", "worsened"):
        assert word not in page.lower()


def test_finished_only_with_the_citys_own_announcement(client):
    assert "The city announced the redesign of 116 St as finished on December 2, 2026" in client.get("/corridors/14").text
    assert "so we don't know" in client.get("/corridors/32").text
    assert "no project announced yet" in client.get("/corridors/1").text


def test_own_speed_is_shown_apart_and_only_when_live(client, session_factory):
    save_own(session_factory, meters=6000, seconds=1500)
    page = client.get("/corridors/39").text
    assert "8.9<small> mph</small>" in page.split('id="own"')[1]
    assert "don't compare it with the official speeds" in page


@pytest.mark.parametrize("meters, seconds, minutes_ago", [(600, 120, 0), (6000, 1500, 30)])
def test_no_own_speed_with_too_few_buses_or_old_data(client, session_factory, meters, seconds, minutes_ago):
    save_own(session_factory, meters, seconds, minutes_ago)
    assert "NOT ENOUGH LIVE BUSES" in client.get("/corridors/39").text


def test_new_official_months_join_the_chart_but_not_the_comparison(client, session_factory):
    before = client.get("/corridors/39").text
    with session_factory() as session:
        session.add(CorridorMonth(corridor=39, month="2026-12", before=7.0, now=7.7, trips_before=900, trips_now=950))
        session.commit()
    after = client.get("/corridors/39").text
    assert "December 2026" in after and "+10.0%" in after
    assert before.split('class="verdict"')[0].split("CHANGE")[1] == after.split('class="verdict"')[0].split("CHANGE")[1]


def test_unknown_corridors_do_not_exist(client):
    assert client.get("/corridors/51").status_code == 404
    assert client.get("/corridors/0").status_code == 404


def test_the_method_page_names_its_limits(client):
    page = client.get("/corridors/method").text
    for text in ("no starting speed and no deadline", "July is left out", "Public holidays", "A test of our own rule", "What to trust least", "approximate"):
        assert text in page


def test_the_csv_has_our_summaries_and_their_source(client):
    response = client.get("/corridors.csv")
    rows = list(csv.DictReader(io.StringIO(response.text)))
    assert response.mimetype == "text/csv" and len(rows) == 50
    assert all("data.ny.gov" in r["source"] for r in rows)
    assert response.cache_control.max_age == 3600
    for r in rows:
        assert (r["mph_now"] == "") == (r["corridor"] in WITHOUT)


def test_the_map_gets_lines_once_and_speeds_every_minute(client):
    lines = client.get("/api/map/corridors")
    assert len(lines.json["corridors"]) == 50 and lines.cache_control.max_age == 3600
    assert client.get("/api/map/corridors", headers={"If-None-Match": lines.headers["ETag"]}).status_code == 304
    speeds = client.get("/api/map/corridor-speeds")
    assert speeds.cache_control.max_age == 60
    by_id = {c["id"]: c for c in speeds.json["corridors"]}
    assert by_id[36]["change"] is None and by_id[36]["verdict"] == "no official speed data"
    assert by_id[1]["ends"] == "ends read from the map, approximate"


def test_percent_uses_a_real_minus_and_no_minus_zero():
    assert [percent(v) for v in (3.14, -3.14, -0.01, 0.01, None)] == ["+3.1%", "\N{MINUS SIGN}3.1%", "0.0%", "0.0%", "--"]


def test_a_part_that_is_finished_is_never_called_the_whole_street(client):
    """Only the north of Flatbush Av is done. Every place we show it has to say so."""
    part = "the part of Flatbush Av north of Grand Army Plaza"
    speeds = {c["id"]: c for c in client.get("/api/map/corridor-speeds").json["corridors"]}
    rows = {r["corridor"]: r for r in csv.DictReader(io.StringIO(client.get("/corridors.csv").text))}
    for text in (client.get("/corridors").text, client.get("/corridors/39").text, speeds[39]["finished"], rows["39"]["what_was_finished"]):
        assert part in text
    assert speeds[1]["finished"] is None and rows["1"]["what_was_finished"] == ""
