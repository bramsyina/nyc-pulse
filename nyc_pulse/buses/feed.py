"""MTA Bus Time's live feed (GTFS-Realtime) -> plain Python rows.

    vehiclePositions  where every bus is, its trip and its next stop
    tripUpdates       when each bus should reach each stop (only fetched while someone
                      is using the map, see fetcher/buses.py)
"""

from dataclasses import dataclass

from nyct_gtfs.compiled_gtfs import gtfs_realtime_pb2

from nyc_pulse.buses.names import route_key

# A rough box around New York City. A position outside it is a GPS mistake.
WEST, SOUTH, EAST, NORTH = -74.30, 40.45, -73.65, 40.98
SEATS = {0: "empty", 1: "many seats", 2: "few seats", 3: "standing room", 4: "very full", 5: "full"}


@dataclass
class BusFix:
    """One bus at one moment."""

    bus: str  # the number painted on the bus
    trip: str
    route: str
    lon: float
    lat: float
    bearing: int
    at: int  # POSIX seconds: when the bus reported this position
    next_stop: str
    seats: str  # "" when the bus doesn't say


def bus_number(vehicle_id: str) -> str:
    """"MTA NYCT_9771" -> "9771"."""
    return vehicle_id.rsplit("_", 1)[-1][:12]


def _message(content: bytes):
    message = gtfs_realtime_pb2.FeedMessage()
    message.ParseFromString(content)
    return message


def parse_positions(content: bytes) -> tuple[int, list[BusFix]]:
    """(when the feed was made, one row per bus). Rows we can't use are left out."""
    message = _message(content)
    fixes: dict[str, BusFix] = {}
    for entity in message.entity:
        if not entity.HasField("vehicle"):
            continue
        v = entity.vehicle
        bus = bus_number(v.vehicle.id)
        lon, lat = v.position.longitude, v.position.latitude
        if not bus or not v.trip.route_id or not v.timestamp or not (WEST < lon < EAST and SOUTH < lat < NORTH):
            continue
        if bus in fixes and fixes[bus].at >= v.timestamp:
            continue  # listed twice: the newest one counts
        fixes[bus] = BusFix(
            bus=bus, trip=v.trip.trip_id, route=route_key(v.trip.route_id), lon=lon, lat=lat,
            bearing=round(v.position.bearing) % 360, at=int(v.timestamp), next_stop=v.stop_id,
            seats=SEATS.get(v.occupancy_status, "") if v.HasField("occupancy_status") else "",
        )
    return int(message.header.timestamp), list(fixes.values())


def parse_times(content: bytes, now: int, ahead_seconds: int = 45 * 60) -> tuple[int, list[tuple]]:
    """(when the feed was made, [(bus, trip, route, [(stop, time), ...])]), only the times
    between a minute ago and `ahead_seconds` from now."""
    message = _message(content)
    rows = []
    for entity in message.entity:
        if not entity.HasField("trip_update"):
            continue
        update = entity.trip_update
        times = []
        for stop in update.stop_time_update:
            when = stop.arrival.time or stop.departure.time
            if stop.stop_id and now - 60 <= when <= now + ahead_seconds:
                times.append((stop.stop_id, int(when)))
        if times and update.trip.trip_id:
            rows.append((bus_number(update.vehicle.id), update.trip.trip_id, route_key(update.trip.route_id), times))
    return int(message.header.timestamp), rows
