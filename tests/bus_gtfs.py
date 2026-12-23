"""A tiny made-up bus timetable: one street, one loop, and one express coach.

    B1   west to east along a straight street, 4 stops 500 m apart; and back again
    B2+  the same street, then around a block and back to its own corner (a loop)
    X9   the straight street too, but it's an express: only the first and last stop
"""

import zipfile

LAT = 40.65
METERS_PER_DEGREE = 84_340  # of longitude, at this latitude (see paths.CITY)


def lon(meters: float) -> float:
    return -73.95 + meters / METERS_PER_DEGREE


STOPS = "stop_id,stop_name,stop_lat,stop_lon\n" + "".join(f"{100 + i},STOP {i},{LAT},{lon(500 * i)}\n" for i in range(4))
ROUTES = {"east": [(lon(m), LAT) for m in range(0, 1501, 50)], "west": [(lon(m), LAT) for m in range(1500, -1, -50)]}
BLOCK = [(lon(1500), LAT), (lon(1500), LAT + 0.002), (lon(1000), LAT + 0.002), (lon(1000), LAT)]
ROUTES["loop"] = ROUTES["east"] + BLOCK[1:]
ROUTES["coach"] = ROUTES["east"]
TRIPS = """route_id,trip_id,service_id,trip_headsign,direction_id,shape_id
B1,e1,W,EAST END,0,east
B1,e2,W,EAST END,0,east
B1,w1,W,WEST END,1,west
B2+,l1,W,SELECT BUS AROUND  THE BLOCK,0,loop
X9,x1,W,FAR AWAY,0,coach
"""
CALLS = {"e1": [100, 101, 102, 103], "e2": [100, 102, 103], "w1": [103, 102, 101, 100], "l1": [100, 101, 102, 103, 102], "x1": [100, 103]}


def stop_times(closed=()) -> str:
    """closed: stops where nobody can get on or off (both types 1), for the trips that call there."""
    return "trip_id,arrival_time,departure_time,stop_id,stop_sequence,pickup_type,drop_off_type\n" + "".join(
        f"{trip},08:{i:02}:00,08:{i:02}:00,{stop},{i + 1},{int((trip, stop) in closed)},{int((trip, stop) in closed)}\n"
        for trip, stops in CALLS.items() for i, stop in enumerate(stops))


SHAPES = "shape_id,shape_pt_lat,shape_pt_lon,shape_pt_sequence\n" + "".join(
    f"{shape},{y},{x},{i}\n" for shape, points in ROUTES.items() for i, (x, y) in enumerate(points)
)


def make_bus_zip(path, closed=()):
    with zipfile.ZipFile(path, "w") as archive:
        for name, body in [("stops.txt", STOPS), ("trips.txt", TRIPS), ("stop_times.txt", stop_times(closed)), ("shapes.txt", SHAPES)]:
            archive.writestr(name, body)
    return path
