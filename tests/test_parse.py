from datetime import datetime, timedelta, timezone

import pytest

from nyc_pulse.fetcher.parse import parse_feed, station_of, trip_uid
from nyc_pulse.lines import FEEDS, LINES_BY_ID, line_for_route
from tests.conftest import fixture_bytes


@pytest.mark.parametrize("feed_id", FEEDS)
def test_every_saved_feed_parses(feed_id):
    parsed = parse_feed(feed_id, fixture_bytes(feed_id))

    assert parsed.feed_id == feed_id
    assert parsed.trips, "every feed had trips at 9 AM"
    assert parsed.arrivals
    # Every line in the feed is one the board knows how to draw.
    assert {trip.line for trip in parsed.trips} <= set(LINES_BY_ID)


@pytest.mark.parametrize("feed_id", FEEDS)
def test_all_times_are_utc_and_close_to_the_feed_time(feed_id):
    parsed = parse_feed(feed_id, fixture_bytes(feed_id))

    assert parsed.feed_timestamp.tzinfo == timezone.utc
    for arrival in parsed.arrivals:
        assert arrival.arrival_time.tzinfo == timezone.utc
        assert abs(arrival.arrival_time - parsed.feed_timestamp) < timedelta(hours=4)


def test_raw_timestamps_are_read_as_utc_not_computer_time():
    # The Staten Island feed was built at 14:00:17 UTC = 9:00:17 AM in New York.
    # nyct-gtfs would give the computer's local time; we must not.
    parsed = parse_feed("gtfs-si", fixture_bytes("gtfs-si"))
    assert parsed.feed_timestamp == datetime(2026, 12, 19, 14, 0, 17, tzinfo=timezone.utc)

    first = parsed.arrivals[0]
    assert first.stop_id == "S24S"
    assert first.arrival_time == datetime(2026, 12, 19, 14, 1, 17, tzinfo=timezone.utc)


def test_trip_fields():
    parsed = parse_feed("gtfs-si", fixture_bytes("gtfs-si"))
    trip = parsed.trips[0]

    assert trip.uid == "20261219_051600_SI..S"
    assert trip.line == "SI"
    assert trip.direction == "S"
    assert trip.headsign == "Tottenville"
    assert trip.final_station_id == "S09"  # Tottenville
    assert trip.underway is True
    assert trip.assigned is True


def test_delay_alert_is_linked_to_its_trip():
    parsed = parse_feed("gtfs", fixture_bytes("gtfs"))

    assert len(parsed.alerts) == 1
    alert = parsed.alerts[0]
    assert alert.trip_uid == "20261219_046200_3..N01X021"
    assert alert.line == "3"
    assert alert.text == "Train delayed"
    assert alert.trip_uid in {trip.uid for trip in parsed.trips}


def test_arrivals_point_to_trips_in_the_same_feed():
    parsed = parse_feed("gtfs-ace", fixture_bytes("gtfs-ace"))
    uids = {trip.uid for trip in parsed.trips}
    assert all(arrival.trip_uid in uids for arrival in parsed.arrivals)


def test_station_of_drops_the_direction_letter():
    assert station_of("127S") == "127"
    assert station_of("A27N") == "A27"
    assert station_of("S24S") == "S24"
    assert station_of("127") == "127"


def test_trip_uid_adds_the_date():
    assert trip_uid("20261219", "054600_A..S") == "20261219_054600_A..S"


def test_express_variants_count_as_their_line():
    assert line_for_route("6X") == "6"
    assert line_for_route("A") == "A"


def test_garbage_bytes_raise_an_error():
    with pytest.raises(Exception):
        parse_feed("gtfs", b"\xff\xff\xff this is not a feed")
