# Buses: research and plan (Phase 1)

Started 23 December 2026. Everything here was read on the official pages named below, or measured
that day. Where something isn't certain it says **unclear**. Nothing is built yet.

## 1. The 50 priority corridors

Source: "Next Stop: Fast Buses, Better Service" (NYC DOT, MTA, July 2026)
- page with the list: <https://www.nyc.gov/html/brt/html/plan/plan.shtml>
- the plan (PDF): <https://www.nyc.gov/html/dot/downloads/pdf/next-stop-fast-buses-better-service.pdf>, list and map on page 19,
  ongoing projects on pages 21 to 24, rapid bus corridors on pages 39 and 40

What the plan does and doesn't say:
- It gives all 50 names, numbers and boroughs, and a map with an arrow for each.
- Only the **28 ongoing projects** have a start and end in words (or, for 10, 14, 29, 44 and 46, only a street or area).
  The other 22 exist only as an arrow on the map: their ends are **unclear**.
- Routes are named for some corridors only. For the rest the plan gives no list.
- Its own numbering disagrees with itself once: the project pages call Ridgewood Busway 26 and 108th Street 27,
  the list and the map say 29 and 26. We follow the list and the map.
- The goal is "20% increase in bus speeds on priority corridors". The plan doesn't name the starting speed or the
  period it's measured from (**unclear**).

The five rapid bus corridors: Flatbush Av (39), Northern Blvd (23), Tremont/Cross Bronx (9),
Kensington-JFK (42) and Utica Av (40).

## 2. Live bus positions (MTA Bus Time, GTFS-Realtime)

- Feeds: `https://gtfsrt.prod.obanyc.com/{vehiclePositions,tripUpdates,alerts}`, key required
  (<https://bustime.mta.info/wiki/Developers/GTFSRt>).
- Terms (<https://www.mta.info/developers/terms-and-conditions>, updated 13 March 2024): free; visitors must get the data
  from **our** server, never MTA's; don't suggest MTA licensed or endorsed the site; don't call the data accurate, complete
  or timely; say so when it runs more than a minute behind; don't change the data (using a part is fine).
- Rate limit: none is written down on those pages (**unclear**). The feed answers `Cache-Control: max-age=10`.
- Measured on Wednesday 23 December, 12:36 PM in New York:

| | vehiclePositions | tripUpdates |
| --- | --- | --- |
| Size | 337 KB | 2.56 MB |
| Rows | 2,411 buses | 4,369 trips, 16 stops each on average |
| Time to parse on this PC | 1 ms | 9 ms |

- Every bus has: trip, route, direction, start date, position, bearing, time, next stop and bus number.
  53% also have how full it is. **No bus has a speed or a "standing at stop" status.**
- A position is 29 seconds old in the middle case, 41 at the 90th percentile. After 30 seconds nearly every bus has a new one.

## 3. Official speeds (MTA Open Data)

- "Bus Route Segment Speeds: Beginning 2025", `kufs-yh3x` on data.ny.gov; 2023 and 2024 are in `58t6-89vi`.
- Average speed, travel time and number of trips between "timepoints" (the bigger stops), per route, direction, day of the
  week, hour and month. About 480,000 rows a month.
- Newest month: **November 2026**, published 12 December. So a month appears about 12 days after it ends.
- No month is missing between January 2025 and November 2026.
- The documentation says "There are no limitations on the data at this time", so a CSV of our own summaries is allowed.
- It includes time spent at stops, at lights and in traffic, but not layovers at the end of the line. MTA calls the numbers
  "coarse estimates". Timepoints can change with each new timetable.
