"""A tiny made-up timetable for the map tests: three stations on a north-south
line with a bend, an express that skips the middle one, and a branch to a
station far away from any shape.

    X01 (north)          A and C stop here
     |  (the track bends east between X01 and X02)
    X02                  A only; the C skips it
     |
    X03 (south)          A, C and G
     \\______ Y09        G only, far away and not on the G's shape
"""

import zipfile

STOPS = """stop_id,stop_name,stop_lat,stop_lon,location_type,parent_station
X01,North Av,40.800,-73.960,1,
X01N,North Av,40.800,-73.960,,X01
X01S,North Av,40.800,-73.960,,X01
X02,Middle St,40.790,-73.965,1,
X02N,Middle St,40.790,-73.965,,X02
X02S,Middle St,40.790,-73.965,,X02
X03,South Sq,40.780,-73.970,1,
X03N,South Sq,40.780,-73.970,,X03
X03S,South Sq,40.780,-73.970,,X03
Y09,Far Point,40.700,-73.800,1,
Y09S,Far Point,40.700,-73.800,,Y09
"""
TRIPS = """route_id,trip_id,service_id,trip_headsign,direction_id,shape_id
A,tA1,Weekday,South Sq,1,A..S01R
A,tA2,Weekday,North Av,0,A..N01R
C,tC1,Weekday,South Sq,1,C..S01R
G,tG1,Weekday,Far Point,1,G..S01R
"""
STOP_TIMES = """trip_id,stop_id,arrival_time,departure_time,stop_sequence
tA1,X01S,08:00:00,08:00:00,1
tA1,X02S,08:02:00,08:02:30,2
tA1,X03S,08:05:00,08:05:00,3
tA2,X03N,08:10:00,08:10:00,1
tA2,X02N,08:12:30,08:13:00,2
tA2,X01N,08:15:00,08:15:00,3
tC1,X01S,08:01:00,08:01:00,1
tC1,X03S,08:05:00,08:05:00,2
tG1,X03S,08:00:00,08:00:00,1
tG1,Y09S,08:20:00,08:20:00,2
"""
BEND = (-73.9600, 40.795)  # about 200 m east of a straight line from X01 to X02
SOUTH = [(-73.960, 40.800), BEND, (-73.965, 40.790), (-73.9675, 40.785), (-73.970, 40.780)]
SHAPES = "shape_id,shape_pt_sequence,shape_pt_lat,shape_pt_lon\n" + "".join(
    f"{shape},{i},{lat},{lon}\n"
    for shape, points in [
        ("A..S01R", SOUTH),
        ("A..N01R", SOUTH[::-1]),
        ("C..S01R", SOUTH),
        ("G..S01R", [(-73.970, 40.780), (-73.972, 40.775)]),  # stops long before Y09
    ]
    for i, (lon, lat) in enumerate(points)
)
CALENDAR = """service_id,monday,tuesday,wednesday,thursday,friday,saturday,sunday,start_date,end_date
Weekday,1,1,1,1,1,0,0,20261101,20270515
"""
FEED_INFO = """feed_publisher_name,feed_version
MTA,map-test
"""


def make_map_zip(tmp_path):
    path = tmp_path / "gtfs_subway.zip"
    with zipfile.ZipFile(path, "w") as archive:
        for name, body in [
            ("stops.txt", STOPS), ("trips.txt", TRIPS), ("stop_times.txt", STOP_TIMES),
            ("shapes.txt", SHAPES), ("calendar.txt", CALENDAR), ("feed_info.txt", FEED_INFO),
        ]:
            archive.writestr(name, body)
    return path
