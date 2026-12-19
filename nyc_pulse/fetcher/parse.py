"""Turn the raw bytes of one MTA feed into plain Python objects.

This module never touches the network or the database, so the tests can feed
it saved sample files from tests/fixtures/.

About time: GTFS-realtime gives every time as POSIX seconds, which are UTC by
definition. The nyct-gtfs library turns those into datetimes in the
*computer's* local zone (Amsterdam on Bram's PC), so we read the raw seconds
ourselves and make UTC datetimes from them.
"""

from dataclasses import dataclass, field
from datetime import datetime, timezone

from nyct_gtfs import NYCTFeed

from nyc_pulse.lines import line_for_route


@dataclass
class ParsedTrip:
    uid: str
    trip_id: str
    train_id: str | None
    route_id: str
    line: str
    direction: str | None
    headsign: str | None
    final_station_id: str | None
    start_date: str
    underway: bool
    assigned: bool


@dataclass
class ParsedArrival:
    trip_uid: str
    stop_id: str
    station_id: str
    line: str
    direction: str | None
    arrival_time: datetime  # UTC


@dataclass
class ParsedAlert:
    trip_uid: str
    line: str
    text: str


@dataclass
class ParsedFeed:
    feed_id: str
    feed_timestamp: datetime  # UTC, when the MTA built this feed
    trips: list[ParsedTrip] = field(default_factory=list)
    arrivals: list[ParsedArrival] = field(default_factory=list)
    alerts: list[ParsedAlert] = field(default_factory=list)


def utc_from_posix(seconds: int) -> datetime:
    return datetime.fromtimestamp(seconds, tz=timezone.utc)


def trip_uid(start_date: str, trip_id: str) -> str:
    """Our id for a trip. The MTA trip id repeats every day, so add the date."""
    return f"{start_date}_{trip_id}"


def station_of(stop_id: str) -> str:
    """Platform ids end in N or S ("127S"); the station id drops that letter."""
    if stop_id and stop_id[-1] in "NS":
        return stop_id[:-1]
    return stop_id


_reader = None


def feed_reader() -> NYCTFeed:
    """One shared nyct-gtfs reader, so its station and route lists load only once.

    The dummy URL is never used: we hand it bytes we downloaded ourselves.
    """
    global _reader
    if _reader is None:
        _reader = NYCTFeed("https://example.invalid/feed", fetch_immediately=False)
    return _reader


def parse_feed(feed_id: str, feed_bytes: bytes) -> ParsedFeed:
    """Parse one feed. Raises an exception if the bytes are not a valid feed."""
    feed = feed_reader()
    feed.load_gtfs_bytes(feed_bytes)
    raw = feed._feed  # the protobuf message, for the raw UTC timestamps

    result = ParsedFeed(feed_id=feed_id, feed_timestamp=utc_from_posix(raw.header.timestamp))
    uid_by_trip_id = {}

    for trip in feed.trips:
        line = line_for_route(trip.route_id)
        start_date = trip._trip_update.trip.start_date
        uid = trip_uid(start_date, trip.trip_id)
        uid_by_trip_id[trip.trip_id] = uid
        stops = list(trip._trip_update.stop_time_update)

        for stop in stops:
            # The first stop of a trip only has a departure time, the rest
            # have an arrival time. Use whichever one is there.
            seconds = stop.arrival.time or stop.departure.time
            if not seconds:
                continue
            result.arrivals.append(
                ParsedArrival(
                    trip_uid=uid,
                    stop_id=stop.stop_id,
                    station_id=station_of(stop.stop_id),
                    line=line,
                    direction=trip.direction,
                    arrival_time=utc_from_posix(seconds),
                )
            )

        result.trips.append(
            ParsedTrip(
                uid=uid,
                trip_id=trip.trip_id,
                train_id=trip.nyc_train_id or None,
                route_id=trip.route_id,
                line=line,
                direction=trip.direction,
                headsign=trip.headsign_text,
                final_station_id=station_of(stops[-1].stop_id) if stops else None,
                start_date=start_date,
                underway=trip.underway,
                assigned=trip.train_assigned,
            )
        )

    for entity in raw.entity:
        if not entity.HasField("alert"):
            continue
        text = _alert_text(entity.alert)
        for informed in entity.alert.informed_entity:
            uid = uid_by_trip_id.get(informed.trip.trip_id)
            if uid is None:
                continue  # an alert for a trip that isn't in this feed
            line = line_for_route(informed.trip.route_id)
            result.alerts.append(ParsedAlert(trip_uid=uid, line=line, text=text))

    return result


def _alert_text(alert) -> str:
    for translation in alert.header_text.translation:
        if translation.text:
            return translation.text[:200]
    return "Alert"
