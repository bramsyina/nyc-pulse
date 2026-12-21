"""Citi Bike: parsing the GBFS feeds, storing them, retention, and our hexagon areas.

The feeds in tests/fixtures/gbfs/ are made up (same format as Citi Bike's,
invented stations): see the README there.
"""

import json
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import func, select

from nyc_pulse.areas import area_of, area_outline
from nyc_pulse.db import BikeHourly, BikeSnapshot, BikeStation, BikeStatus
from nyc_pulse.fetcher.bikes import (
    delete_old_bike_data,
    fetch_bike_status,
    parse_feed_urls,
    parse_station_information,
    parse_station_status,
    station_state,
)
from nyc_pulse.fetcher.polite import Download
from tests.conftest import FIXTURES

GBFS = FIXTURES / "gbfs"
FEED_UPDATED = datetime(2026, 12, 19, 14, 20, tzinfo=timezone.utc)
NOW = FEED_UPDATED + timedelta(seconds=5)


def gbfs(name: str) -> dict:
    return json.loads((GBFS / f"{name}.json").read_text(encoding="utf-8"))


class FakeCitiBike:
    """Stands in for the network: serves the fixture files, answers "not
    modified" when asked for a file it already sent with the same ETag, and
    counts what was asked."""

    def __init__(self):
        self.files = {name: gbfs(name) for name in ("gbfs", "station_information", "station_status", "system_regions")}
        self.requests = []

    def __call__(self, url, state, now):
        name = url.rsplit("/", 1)[-1].removesuffix(".json")
        self.requests.append(name)
        body = json.dumps(self.files[name]).encode()
        etag = f'"{hash(body)}"'
        state.fetched_at = now
        if state.etag == etag:
            return Download(changed=False)
        state.etag = etag
        return Download(changed=True, content=body)


# --- parsing ------------------------------------------------------------------------


def test_feed_urls_come_from_the_discovery_file():
    urls = parse_feed_urls(gbfs("gbfs"))
    assert urls["station_status"] == "https://gbfs.example.test/2.3/en/station_status.json"


def test_station_information_keeps_real_stations_with_their_region_and_area():
    rows = {row["station_id"]: row for row in parse_station_information(gbfs("station_information"), gbfs("system_regions"))}
    assert "st-9" not in rows  # no docks: not a usable station
    assert rows["st-1"]["region"] == "New York"
    assert rows["st-6"]["region"] == "Jersey City"
    assert rows["st-1"]["capacity"] == 30
    assert rows["st-1"]["area"] == area_of(40.7540, -73.9870)


def test_station_status_counts_ebikes_inside_bikes_and_spots_closed_stations():
    updated, ttl, rows = parse_station_status(gbfs("station_status"))
    rows = {row["station_id"]: row for row in rows}
    assert updated == FEED_UPDATED and ttl == 60
    assert (rows["st-1"]["bikes"], rows["st-1"]["ebikes"], rows["st-1"]["docks"]) == (12, 4, 17)
    assert rows["st-1"]["in_service"] is True
    assert rows["st-5"]["in_service"] is False  # installed, but not renting or returning
    assert rows["st-7"]["in_service"] is False  # not installed


@pytest.mark.parametrize(("bikes", "docks", "in_service", "state"), [
    (0, 0, False, "closed"),  # a closed station is never "empty"
    (5, 5, False, "closed"),
    (0, 19, True, "empty"),
    (25, 0, True, "full"),
    (2, 16, True, "few"),
    (3, 16, True, "ok"),
])
def test_station_state(bikes, docks, in_service, state):
    assert station_state(bikes, docks, in_service) == state


# --- storing --------------------------------------------------------------------------


def test_first_read_stores_stations_status_snapshots_and_this_hour(session_factory):
    citibike = FakeCitiBike()
    with session_factory() as session:
        note = fetch_bike_status(session, NOW, download=citibike)
        assert note == "bikes 5/7 in service, 1 empty"
        assert session.scalar(select(func.count()).select_from(BikeStation)) == 7
        statuses = {s.station_id: s for s in session.scalars(select(BikeStatus))}
        assert set(statuses) == {f"st-{n}" for n in range(1, 8)}  # st-8 unknown: ignored
        assert session.scalar(select(func.count()).select_from(BikeSnapshot)) == 7
        hourly = {h.station_id: h for h in session.scalars(select(BikeHourly))}
        assert set(hourly) == {"st-1", "st-2", "st-3", "st-4", "st-6"}  # in service only
        assert hourly["st-2"].empty_samples == 1 and hourly["st-3"].full_samples == 1


def test_the_feed_is_never_read_sooner_than_its_ttl(session_factory):
    citibike = FakeCitiBike()
    with session_factory() as session:
        fetch_bike_status(session, NOW, download=citibike)
        asked = len(citibike.requests)
        assert fetch_bike_status(session, FEED_UPDATED + timedelta(seconds=59), download=citibike) is None
        assert len(citibike.requests) == asked  # not even asked


def test_a_later_read_adds_a_snapshot_only_for_stations_that_changed(session_factory):
    citibike = FakeCitiBike()
    with session_factory() as session:
        fetch_bike_status(session, NOW, download=citibike)
        status = citibike.files["station_status"]
        status["last_updated"] += 60
        status["data"]["stations"][0]["num_bikes_available"] = 7  # st-1: 12 -> 7
        fetch_bike_status(session, NOW + timedelta(seconds=60), download=citibike)

        snapshots = session.scalars(select(BikeSnapshot).where(BikeSnapshot.station_id == "st-1").order_by(BikeSnapshot.at))
        assert [s.bikes for s in snapshots] == [12, 7]
        assert session.scalar(select(func.count()).select_from(BikeSnapshot)) == 8
        st1 = session.scalar(select(BikeHourly).where(BikeHourly.station_id == "st-1"))
        assert (st1.samples, st1.bikes_sum, st1.min_bikes) == (2, 19, 7)
        assert session.get(BikeStatus, "st-1").bikes == 7


def test_an_unchanged_feed_is_not_downloaded_again(session_factory):
    citibike = FakeCitiBike()
    with session_factory() as session:
        fetch_bike_status(session, NOW, download=citibike)
        assert fetch_bike_status(session, NOW + timedelta(seconds=60), download=citibike) is None
        assert session.scalar(select(func.count()).select_from(BikeSnapshot)) == 7


def test_old_bike_data_is_deleted_after_its_keep_time(session_factory):
    with session_factory() as session:
        fetch_bike_status(session, NOW, download=FakeCitiBike())
        # 8 days later: the snapshots go, the hourly summary (kept 6 weeks) stays.
        assert delete_old_bike_data(session, NOW + timedelta(days=8)) == 7
        assert session.scalar(select(func.count()).select_from(BikeHourly)) == 5
        assert delete_old_bike_data(session, NOW + timedelta(days=43)) == 5
        assert session.scalar(select(func.count()).select_from(BikeStatus)) == 7  # "now" is never deleted


# --- areas ----------------------------------------------------------------------------


def test_hexagon_areas_have_closed_outlines_around_their_own_center():
    area = area_of(40.7540, -73.9870)
    ring = area_outline(area)
    assert len(ring) == 7 and ring[0] == ring[-1]
    center_lon = sum(p[0] for p in ring[:6]) / 6
    center_lat = sum(p[1] for p in ring[:6]) / 6
    assert area_of(center_lat, center_lon) == area
    # About 520 m across: a point 700 m north is in another hexagon.
    assert area_of(40.7540 + 700 / 110_540, -73.9870) != area
