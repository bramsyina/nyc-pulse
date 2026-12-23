"""Make nyc_pulse/buses/data/corridors.json: the city's 50 priority bus corridors as lines.

Run this only when the plan or our reading of it changes (needs the bus timetable in the
local database, see nyc_pulse/fetcher/buses.py):

    python scripts/build_corridors.py

Sources
- The list, the 28 ongoing projects and the ends in words: "Next Stop: Fast Buses, Better
  Service" (NYC DOT and MTA, July 2026), pages 19 to 24.
- Ends that the plan only draws: read from the map on page 19 after lining it up with the
  city's official borough outlines (29.7 m per pixel). The arrows are drawn loosely, so these
  ends are approximate, and the site says so.
- The line itself: the path of a bus route that runs along the corridor today (MTA GTFS),
  cut at both ends. Crossings: NYC street centerline (inkn-q76z).

Each corridor has one or more legs: (route, start, end). A place is a crossing of two streets,
("E FORDHAM RD", "SEDGWICK AVE"), or a [lon, lat] read from the map. A leg is used in every
direction that really passes both places, so a one-way avenue gets one line. A fourth
value limits it to one direction, for streets where the two directions turn off differently.
"""

import json
import math
import sys
from pathlib import Path as File

import requests
from sqlalchemy import func, select

sys.path.insert(0, str(File(__file__).resolve().parents[1]))
from nyc_pulse.buses.paths import Path, unpack, unpack_stops  # noqa: E402
from nyc_pulse.db import BusPattern, BusTrip, make_engine, make_session_factory  # noqa: E402

OUT = File(__file__).resolve().parents[1] / "nyc_pulse" / "buses" / "data" / "corridors.json"
STREETS = "https://data.cityofnewyork.us/resource/inkn-q76z.json"
METERS_PER_LON, METERS_PER_LAT = 84_340, 111_050
CLOSE_M = 130  # a direction counts when its path passes this close to both places
BORO = {"MN": "1", "BX": "2", "BK": "3", "QN": "4", "SI": "5"}

# id: (name in the plan, boroughs, from, to, where the ends come from, legs, note)
C = {
    1: ("E Gun Hill Rd", "BX", "Bainbridge Av", "Eastchester Rd", "map", [("BX28", ("E GUN HILL RD", "BAINBRIDGE AVE"), ("E GUN HILL RD", "EASTCHESTER RD"))], ""),
    2: ("E Kingsbridge Rd", "BX", "Broadway", "E Fordham Rd", "map", [("BX9", [-73.90847, 40.87556], ("E FORDHAM RD", "E KINGSBRIDGE RD"))], ""),
    3: ("E Fordham Rd", "BX", "Sedgwick Av", "Boston Rd", "plan", [("BX12", ("W FORDHAM RD", "SEDGWICK AVE"), ("PELHAM PKWY", "BOSTON RD"))], ""),
    4: ("White Plains Rd", "BX", "Waring Av", "Gildersleeve Av", "map", [("BX39", ("WHITE PLAINS RD", "WARING AVE"), [-73.85596, 40.80936])], ""),
    5: ("E Tremont Ave", "BX", "Webster Av", "Southern Blvd", "plan", [("BX36", ("E TREMONT AVE", "WEBSTER AVE"), ("E TREMONT AVE", "SOUTHERN BLVD"))], ""),
    6: ("Grand Concourse", "BX", "E 149 St", "Mosholu Pkwy", "map", [("BX1", ("GRAND CONC", "E 149 ST"), [-73.88517, 40.87732])], ""),
    7: ("3rd Ave (BX)", "BX", "E 138 St", "E 184 St", "map", [("BX21", ("3 AVE", "E 138 ST"), ("3 AVE", "E 156 ST")), ("BX15", ("3 AVE", "E 156 ST"), ("3 AVE", "E 184 ST"))], ""),
    8: ("Southern Blvd", "BX", "Longwood Av", "E 183 St", "map", [("BX19", ("SOUTHERN BLVD", "LONGWOOD AVE"), [-73.88108, 40.85083])], ""),
    9: ("Tremont/Cross Bronx", "BX", "Wadsworth Av (Manhattan)", "E 177 St", "map", [("BX36", [-73.93440, 40.85016], [-73.8781, 40.8405])],
        "East of here the plan's map doesn't show which street it follows, so that part isn't counted."),
    10: ("South Bronx Crosstown", "BX", "Broadway (Manhattan)", "White Plains Rd", "map",
         [("BX6+", ("W 155 ST", "BROADWAY"), ("HUNTS POINT AVE", "SOUTHERN BLVD")), ("BX5", ("HUNTS POINT AVE", "SOUTHERN BLVD"), ("STORY AVE", "WHITE PLAINS RD"))],
         "The plan names the Bx6 SBS route, but no start or end."),
    11: ("Upper Manhattan North-South", "MN", "W 220 St", "Cathedral Pkwy (W 110 St)", "map",
         [("M100", ("BROADWAY", "W 220 ST"), ("AMSTERDAM AVE", "W 125 ST")), ("M11", ("AMSTERDAM AVE", "W 125 ST"), ("AMSTERDAM AVE", "W 111 ST"))],
         "The plan names no streets. The arrow lies along Broadway and Amsterdam Av."),
    12: ("125th St", "MN", "Broadway", "1 Av", "map", [("M125", ("W 125 ST", "BROADWAY"), ("E 125 ST", "1 AVE"), 0), ("M125", ("W 125 ST", "BROADWAY"), ("E 125 ST", "2 AVE"), 1)], ""),
    13: ("Lexington Ave (95-125)", "MN", "E 125 St", "E 95 St", "plan", [("M101", ("LEXINGTON AVE", "E 125 ST"), ("LEXINGTON AVE", "E 95 ST"))], ""),
    14: ("116th St", "MN", "W 106 St (Manhattan Av)", "Pleasant Av", "map", [("M116", [-73.96102, 40.79870], ("E 116 ST", "PLEASANT AVE"), 1), ("M116", [-73.96102, 40.79870], ("E 116 ST", "1 AVE"), 0)],
         "The plan names the streets, but no start or end."),
    15: ("79th St", "MN", "Riverside Dr", "East End Av", "plan", [("M79+", ("W 79 ST", "W END AVE"), ("E 79 ST", "E END AVE"))],
         "Our line starts one block east of Riverside Dr, because buses turn around there."),
    16: ("Midtown Crosstown", "MN", "12 Av", "1 Av", "map", [("M50", ("W 50 ST", "11 AVE"), ("E 50 ST", "1 AVE")), ("M50", ("W 49 ST", "11 AVE"), ("E 49 ST", "1 AVE"))],
         "The plan names no streets. The arrow lies along the M50 bus route, on 49 and 50 Sts."),
    17: ("34th St", "MN", "9 Av", "3 Av", "plan", [("M34+", ("W 34 ST", "9 AVE"), ("E 34 ST", "3 AVE"))], ""),
    18: ("9th Ave", "MN", "W 50 St", "W 32 St", "plan", [("M11", ("9 AVE", "W 50 ST"), ("9 AVE", "W 33 ST"))], ""),
    19: ("Lexington Ave (52-60)", "MN", "E 60 St", "E 52 St", "plan", [("M101", ("LEXINGTON AVE", "E 60 ST"), ("LEXINGTON AVE", "E 52 ST"))], ""),
    20: ("6th Ave", "MN", "Lispenard St", "59 St", "plan", [("M55", ("AVE OF THE AMERICAS", "LISPENARD ST"), ("AVE OF THE AMERICAS", "W 16 ST")), ("M7", ("AVE OF THE AMERICAS", "W 16 ST"), ("AVE OF THE AMERICAS", "W 58 ST"))], ""),
    21: ("Madison Ave", "MN", "E 23 St", "E 42 St", "plan", [("M1", ("MADISON AVE", "E 26 ST"), ("MADISON AVE", "E 42 ST"))], ""),
    22: ("Broadway (MN)", "MN", "14 St", "Houston St", "plan", [("M1", ("BROADWAY", "E 10 ST"), ("BROADWAY", "W HOUSTON ST"))], ""),
    23: ("Northern Blvd", "QN", "Thomson Av (Jackson Av)", "Parsons Blvd", "map", [("Q63", ("JACKSON AVE", "THOMSON AVE"), ("NORTHERN BLVD", "MAIN ST")), ("Q28", ("NORTHERN BLVD", "UNION ST"), ("NORTHERN BLVD", "PARSONS BLVD"))], ""),
    24: ("Jackson Heights Hub", "QN", "Northern Blvd (Broadway)", "Whitney Av and 82 St", "map",
         [("Q18", ("BROADWAY", "NORTHERN BLVD"), ("BROADWAY", "58 ST")), ("Q70+", ("BROADWAY", "75 ST"), ("BROADWAY", "69 ST")), ("Q53+", ("BROADWAY", "75 ST"), [-73.87944, 40.74107]), ("Q32", ("ROOSEVELT AVE", "74 ST"), ("ROOSEVELT AVE", "81 ST"))],
         "The plan names Broadway from the BQE to Roosevelt Av. The rest is an arrow with three ends."),
    25: ("Grand Ave/Grand St", "BK QN", "Metropolitan Av", "Queens Blvd", "plan", [("Q59", ("GRAND ST", "METROPOLITAN AVE"), ("GRAND AVE", "QUEENS BLVD"))], ""),
    26: ("108th St", "QN", "Queens Blvd", "Astoria Blvd", "plan", [("Q23", ("108 ST", "QUEENS BLVD"), ("108 ST", "ASTORIA BLVD"))], ""),
    27: ("Main St/Linden Pl", "QN", "73 Av", "25 Av (Ulmer St)", "map", [("Q44+", ("MAIN ST", "73 AVE"), ("MAIN ST", "NORTHERN BLVD")), ("Q25", ("LINDEN PL", "NORTHERN BLVD"), ("ULMER ST", "25 AVE"))], ""),
    28: ("Kissena Blvd/Union St/Parsons Blvd", "QN", "Archer Av", "26 Av", "map", [("Q25", ("PARSONS BLVD", "JAMAICA AVE"), ("KISSENA BLVD", "MAIN ST")), ("Q44+", ("UNION ST", "NORTHERN BLVD"), ("UNION ST", "26 AVE"))], ""),
    29: ("Ridgewood Busway", "QN", "St Nicholas Av", "Fresh Pond Rd", "map", [("Q58", ("PALMETTO ST", "ST NICHOLAS AVE"), ("FRESH POND RD", "PUTNAM AVE"))],
         "The busway isn't built yet. We follow the Q58, which runs beside it today."),
    30: ("Woodhaven/Metropolitan", "QN", "73 Av", "Yellowstone Blvd", "plan", [("Q53+", ("WOODHAVEN BLVD", "73 AVE"), ("WOODHAVEN BLVD", "YELLOWSTONE BLVD"))], ""),
    31: ("Woodhaven (Union Tpke-107 Av)", "QN", "Union Tpke", "107 Av", "plan", [("Q53+", ("WOODHAVEN BLVD", "UNION TPKE"), ("CROSS BAY BLVD", "107 AVE"))], ""),
    32: ("Jamaica Ave", "QN", "Sutphin Blvd", "169 St", "plan", [("Q54", ("JAMAICA AVE", "SUTPHIN BLVD"), ("JAMAICA AVE", "169 ST"))], ""),
    33: ("Merrick Blvd", "QN", "Liberty Av", "Linden Blvd", "plan", [("Q5", ("MERRICK BLVD", "LIBERTY AVE"), ("MERRICK BLVD", "LINDEN BLVD"))], ""),
    34: ("Sutphin/Guy R Brewer Blvd", "QN", "Archer Av", "147 Av", "map", [("Q111", ("GUY R BREWER BLVD", "ARCHER AVE"), ("GUY R BREWER BLVD", "147 AVE"))],
         "The map only shows Guy R Brewer Blvd, so the Sutphin Blvd part isn't counted."),
    35: ("Bedford Ave", "BK", "Nassau Av", "Broadway", "map", [("B62", ("BEDFORD AVE", "NASSAU AVE"), ("BEDFORD AVE", "BROADWAY"))], ""),
    36: ("Marcy Ave", "BK", "Borinquen Pl", "Broadway", "plan", [("B24", ("MARCY AVE", "BORINQUEN PL"), ("MARCY AVE", "BROADWAY"))], ""),
    37: ("Livingston St", "BK", "Gallatin Pl", "Court St", "plan", [("B45", ("LIVINGSTON ST", "GALLATIN PL"), ("LIVINGSTON ST", "COURT ST"))], ""),
    38: ("DeKalb/Lafayette", "BK", "Broadway", "Flatbush Av", "plan", [("B38", ("DEKALB AVE", "BROADWAY"), [-73.9815, 40.6905]), ("B38", ("LAFAYETTE AVE", "ASHLAND PL"), ("LAFAYETTE AVE", "PATCHEN AVE"))], ""),
    39: ("Flatbush Ave", "BK", "Livingston St", "Marine Pkwy Bridge", "map", [("B41", ("FLATBUSH AVE", "LIVINGSTON ST"), ("FLATBUSH AVE", "AVE U")), ("Q35", ("FLATBUSH AVE", "AVE U"), [-73.8848, 40.5730])],
         "The plan names Livingston St to Grand Army Plaza. The rest is the longest arrow on the map."),
    40: ("Utica Ave", "BK", "Marcy Av (Broadway)", "Avenue M", "map", [("B46", ("BROADWAY", "MARCY AVE"), ("UTICA AVE", "AVE M"))], ""),
    41: ("Church Ave", "BK", "McDonald Av", "Rockaway Pkwy", "map", [("B35", ("CHURCH AVE", "MCDONALD AVE"), ("CHURCH AVE", "ROCKAWAY PKWY"))], ""),
    42: ("Kensington-JFK", "BK QN", "McDonald Av (Church Av)", "JFK Airport (Lefferts Blvd)", "map",
         [("B35", ("CHURCH AVE", "MCDONALD AVE"), ("CHURCH AVE", "E 98 ST")), ("B15", ("CHURCH AVE", "E 98 ST"), [-73.8245, 40.6617])],
         "The plan names the streets, but no start or end."),
    43: ("Linden Blvd", "BK QN", "Fountain Av", "Conduit Av", "plan", [("B15", ("LINDEN BLVD", "FOUNTAIN AVE"), ("LINDEN BLVD", "S CONDUIT AVE"))], ""),
    44: ("South Brooklyn Crosstown", "BK", "Ocean Pkwy", "Pennsylvania Av (Seaview Av)", "map", [("B82+", [-73.96803, 40.60495], [-73.8790, 40.6430])],
         "The plan names the B82 SBS route, but no start or end."),
    45: ("Avenue J", "BK", "E 3 St", "Bedford Av", "map", [("B11", ("AVE J", "CONEY ISLAND AVE"), ("AVE J", "BEDFORD AVE")), ("B6", ("AVE J", "E 5 ST"), ("AVE J", "OCEAN AVE"))], ""),
    46: ("Bay Parkway", "BK", "E 3 St", "Bay 37 St (Cropsey Av)", "map", [("B6", [-73.97336, 40.62314], [-73.9934, 40.5933])], "The plan names the streets, but no start or end."),
    47: ("86th St (BK)", "BK", "4 Av", "McDonald Av", "map", [("B1", ("86 ST", "4 AVE"), [-73.97437, 40.58975])], ""),
    48: ("Bay St (SI)", "SI", "St George Ferry", "Townsend Av", "map", [("S51", [-74.0735, 40.6430], ("BAY ST", "TOWNSEND AVE"))], ""),
    49: ("Victory Blvd", "SI", "Bay St", "Little Clove Rd", "plan", [("S62", ("VICTORY BLVD", "BAY ST"), ("VICTORY BLVD", "LITTLE CLOVE RD"))], ""),
    50: ("Richmond Ave", "SI", "Bowles Av (Morningstar Rd)", "Genesee Av", "map", [("S44", [-74.14682, 40.62823], ("RICHMOND AVE", "FOREST AVE")), ("S59", ("RICHMOND AVE", "FOREST AVE"), ("RICHMOND AVE", "GENESEE AVE"))], ""),
}
ONGOING = [3, 5, 10, 14, 15, 17, 18, 19, 20, 21, 22, 24, 25, 26, 29, 30, 31, 32, 33, 34, 36, 37, 38, 39, 43, 44, 46, 49]
RAPID = [9, 23, 39, 40, 42]
# Only what the city itself announced as finished: (date, what, page). Checked on December 23, 2026.
# For every other project the site says that we don't know.
NEWS = "https://www.nyc.gov/mayors-office/news/2026/"
FINISHED = {
    3: ("2026-12-11", "the redesign of Fordham Rd", NEWS + "12/fast-buses--mayor-mamdani-completes-long-delayed-fordham-road-of"),
    5: ("2026-09-23", "the Tremont Av busway", NEWS + "09/fast-buses--mayor-mamdani-completes-the-bronx-s-first-busway-on-"),
    14: ("2026-12-02", "the redesign of 116 St", NEWS + "12/no-more-buses-at-a-walking-pace--mayor-mamdani-delivers-faster-s"),
    19: ("2026-07-07", "the Lexington Av bus lane project", NEWS + "07/fast-buses--faster-commutes--mayor-mamdani-completes-madison-and"),
    21: ("2026-07-07", "the Madison Av bus lane project", NEWS + "07/fast-buses--faster-commutes--mayor-mamdani-completes-madison-and"),
    39: ("2026-11-17", "the redesign of the part of Flatbush Av north of Grand Army Plaza",
         NEWS + "11/mayor-mamdani-delivers-faster-buses-on-flatbush-avenue--laying-g"),
}


def meters(a, b) -> float:
    return math.hypot((a[0] - b[0]) * METERS_PER_LON, (a[1] - b[1]) * METERS_PER_LAT)


class Crossings:
    """Where two streets meet, from the city's street centerline."""

    def __init__(self):
        self.cache_file = OUT.with_name("crossings-cache.json")
        self.known = json.loads(self.cache_file.read_text("utf-8")) if self.cache_file.exists() else {}

    def points(self, street: str, boroughs: list[str]) -> list:
        key = f"{street}|{','.join(boroughs)}"
        if key not in self.known:
            codes = ",".join(f"'{b}'" for b in boroughs)
            answer = requests.get(STREETS, timeout=60, headers={"User-Agent": "nyc-pulse/0.5"}, params={
                "$select": "the_geom", "$limit": 5000, "$where": f"stname_label='{street}' and boroughcode in({codes})"})
            answer.raise_for_status()
            self.known[key] = [line for row in answer.json() for line in row["the_geom"]["coordinates"]]
        return self.known[key]

    def find(self, streets: tuple[str, str], boroughs: list[str]) -> list[float]:
        a, b = (self.points(street, boroughs) for street in streets)
        if not a or not b:
            raise LookupError(f"unknown street in {streets}: {len(a)} and {len(b)} pieces")
        gap, p, q = min(((meters(p, q), p, q) for la in a for p in la for lb in b for q in lb), key=lambda t: t[0])
        if gap > 60:
            raise LookupError(f"{streets} don't meet ({gap:.0f} m apart)")
        return [(p[0] + q[0]) / 2, (p[1] + q[1]) / 2]

    def save(self):
        self.cache_file.write_text(json.dumps(self.known), "utf-8")


def passes(path: Path, place) -> list[float]:
    """Where a path passes a place (meters along it). Buses that turn around pass it more than once."""
    spots = [(meters(path.at(m), place), m) for m in range(0, int(path.meters) + 1, 10)]
    nearest = min(spots)[0]
    return [m for away, m in spots if away <= nearest + 25] if nearest <= CLOSE_M else []


def cut(patterns, start, end, only=None) -> list:
    """One line per direction in which a pattern passes both places, the busiest pattern first."""
    lines = {}
    for direction, path in patterns:
        if direction in lines or only not in (None, direction):
            continue
        # The shortest way from one end to the other, so turnaround loops stay out.
        pieces = [(abs(b - a), min(a, b), max(a, b)) for a in passes(path, start) for b in passes(path, end) if abs(b - a) > 150]
        if pieces:
            _, first, last = min(pieces)
            lines[direction] = path.piece(first, last)
    return list(lines.values())


def main():
    crossings = Crossings()
    result, problems = [], []
    with make_session_factory(make_engine())() as session:
        trips = dict(session.execute(select(BusTrip.pattern_id, func.count()).group_by(BusTrip.pattern_id)).all())

        def patterns_of(route):
            rows = session.scalars(select(BusPattern).where(BusPattern.route == route)).all()
            rows.sort(key=lambda p: -trips.get(p.id, 0))
            return [(p.direction, Path(unpack(p.coords), unpack_stops(p.stops), p.meters)) for p in rows]

        for number, (name, boroughs, start, end, source, legs, note) in C.items():
            codes = [BORO[b] for b in boroughs.split()] + (["1"] if number in (9, 10) else [])
            lines = []
            for route, a, b, *only in legs:
                try:
                    a, b = (crossings.find(place, codes) if isinstance(place, tuple) else place for place in (a, b))
                except LookupError as error:
                    problems.append(f"{number} {name}: {error}")
                    continue
                found = cut(patterns_of(route), a, b, *only)
                if not found:
                    problems.append(f"{number} {name}: the {route} doesn't pass both ends")
                lines += found
            coords = [[[round(x, 5), round(y, 5)] for x, y in line] for line in lines]
            result.append({"id": number, "name": name, "boroughs": boroughs.split(), "from": start, "to": end, "ends": source,
                           "ongoing": number in ONGOING, "rapid": number in RAPID,
                           "finished": dict(zip(("date", "what", "url"), FINISHED[number])) if number in FINISHED else None, "note": note, "lines": coords})
            crossings.save()
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text("[\n" + ",\n".join(json.dumps(c, separators=(",", ":"), ensure_ascii=False) for c in result) + "\n]\n", "utf-8", newline="\n")
    for corridor in result:
        lengths = [sum(meters(p, q) for p, q in zip(line, line[1:])) for line in corridor["lines"]]
        print(f"{corridor['id']:2} {corridor['name'][:28]:28} {corridor['ends']:4} {[round(m) for m in lengths]}")
    print(*(problems or ["no problems"]), sep="\n")


if __name__ == "__main__":
    main()
