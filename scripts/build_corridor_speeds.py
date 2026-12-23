"""Make nyc_pulse/buses/data/corridor-speeds.json: official speeds on the 50 corridors.

    python scripts/build_corridor_speeds.py                 downloads what's missing, then calculates
    python scripts/build_corridor_speeds.py --downloads D   uses folder D for the downloads

It asks data.ny.gov for one month, weekday and hour at a time (1,320 small requests, about
15 minutes the first time) and needs the bus timetable in the local database. How the comparison
works: nyc_pulse/buses/speeds.py. New months are added on the server (fetcher/corridors.py), so
this script is only needed when the corridors or the method change.
"""

import argparse
import gzip
import json
import sys
import time
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from datetime import date
from pathlib import Path as File

import requests
from sqlalchemy import select

ROOT = File(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from nyc_pulse.buses import speeds  # noqa: E402
from nyc_pulse.buses.corridors import BOROUGHS, all_corridors  # noqa: E402
from nyc_pulse.buses.paths import Path, unpack, unpack_stops  # noqa: E402
from nyc_pulse.db import BusPattern, make_engine, make_session_factory  # noqa: E402

OUT = ROOT / "nyc_pulse" / "buses" / "data" / "corridor-speeds.json"
MONTHS = range(1, 12)  # January to November: both years have these


def file_name(year: int, month: int, day: str, hour: int) -> str:
    return f"{year}-{month:02}-{day}-{hour:02}.csv.gz"


def download(folder: File, job: tuple) -> None:
    target = folder / file_name(*job)
    if target.exists():
        return
    for wait in (0, 20, 60):
        time.sleep(wait)
        response = requests.get(speeds.DATASET, params=speeds.query(*job), headers={"User-Agent": "nyc-pulse/0.5"}, timeout=90)
        if response.ok:
            target.write_bytes(gzip.compress(response.content))
            return
    raise SystemExit(f"{job}: data.ny.gov answered {response.status_code}")


def pair_of(args: tuple) -> tuple[int, dict, dict]:
    """One month in both years: (month, pairs per stretch, borough of each stretch)."""
    folder, month = args
    rows = {}
    for year in (speeds.BEFORE_YEAR, speeds.NOW_YEAR):
        files = [folder / file_name(year, month, day, hour) for day in speeds.DAYS for hour in speeds.HOURS]
        rows[year] = [row for f in files for row in speeds.read_rows(gzip.decompress(f.read_bytes()).decode())]
    skip = speeds.holiday_weekdays(month, (speeds.BEFORE_YEAR, speeds.NOW_YEAR))
    pairs = speeds.pair_month(rows[speeds.BEFORE_YEAR], rows[speeds.NOW_YEAR], skip)
    return month, pairs, {row.stretch: row.borough for row in rows[speeds.NOW_YEAR]}


def numbers(pair: speeds.Pair) -> dict:
    return {"before": round(pair.before, 3), "now": round(pair.now, 3), "trips_before": pair.trips_before,
            "trips_now": pair.trips_now, "cells": pair.cells}


def before_the_plan(months: dict, chosen: tuple, covered: float) -> dict | None:
    """The same comparison and the same rules, for months before the plan."""
    pairs = [months[m] for m in chosen if m in months]
    return {**numbers(speeds.total(pairs)), "direction": speeds.direction(pairs)} if speeds.verdict(pairs, covered) == "ok" else None


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--downloads", type=File, default=ROOT / "data" / "official-speeds")
    folder = parser.parse_args().downloads
    folder.mkdir(parents=True, exist_ok=True)
    jobs = [(year, month, day, hour) for month in MONTHS for year in (speeds.BEFORE_YEAR, speeds.NOW_YEAR)
            for day in speeds.DAYS for hour in speeds.HOURS]
    with ThreadPoolExecutor(4) as pool:
        list(pool.map(lambda job: download(folder, job), jobs))

    by_month, boroughs = {}, {}
    with ProcessPoolExecutor(4) as pool:
        for month, pairs, where in pool.map(pair_of, [(folder, month) for month in MONTHS]):
            by_month[month] = pairs
            boroughs.update(where)

    paths = defaultdict(list)
    with make_session_factory(make_engine())() as session:
        for row in session.scalars(select(BusPattern)):
            paths[row.route].append(Path(unpack(row.coords), unpack_stops(row.stops), row.meters))
    near = {c["id"]: speeds.NearLines(c["lines"]) for c in all_corridors()}
    pieces, shares = {}, {}
    for stretch in {s for pairs in by_month.values() for s in pairs}:
        piece = speeds.stretch_piece(paths.get(stretch[0], []), stretch[1], stretch[2])
        if piece:
            pieces[stretch], shares[stretch] = piece, speeds.shares_on(piece, near)

    compared = [by_month[m] for m in speeds.COMPARE_MONTHS]
    known = sum(p.trips_now for pairs in compared for s, p in pairs.items() if s in pieces)
    everything = sum(p.trips_now for pairs in compared for p in pairs.values())
    print(f"{len(pieces)} stretches with a path, {known / everything:.1%} of the bus trips")

    corridors = {}
    for c in all_corridors():
        found = {s: on[c["id"]] for s, on in shares.items() if c["id"] in on}
        chosen, covered, partly = speeds.choose_stretches(c["lines"], found, pieces)
        months = {m: speeds.total([p for s, p in by_month[m].items() if s in set(chosen)]) for m in MONTHS}
        fair = [months[m] for m in speeds.COMPARE_MONTHS]
        state = speeds.verdict(fair, covered)
        corridors[c["id"]] = {
            "state": state, "direction": speeds.direction(fair) if state == "ok" else "", **numbers(speeds.total(fair)),
            "covered": round(covered, 2), "partly": partly, "earlier": before_the_plan(months, speeds.EARLIER_MONTHS, covered),
            "test": before_the_plan(months, speeds.TEST_MONTHS, covered), "stretches": chosen, "months": {m: numbers(p) for m, p in months.items() if p.cells}}

    taken = {tuple(s) for c in corridors.values() for s in c["stretches"]}
    elsewhere = {}
    for code, name in BOROUGHS.items():
        others = {s for s, on in shares.items() if boroughs.get(s) == name and s not in taken and max(on.values(), default=0) <= speeds.SHARE_ELSEWHERE}
        months = {m: speeds.total([p for s, p in by_month[m].items() if s in others]) for m in MONTHS}
        elsewhere[code] = {**numbers(speeds.total([months[m] for m in speeds.COMPARE_MONTHS])), "stretches": len(others),
                           "miles": round(speeds.total([months[m] for m in speeds.COMPARE_MONTHS]).miles),
                           "months": {m: numbers(p) for m, p in months.items()}}

    result = {"made": date.today().isoformat(), "newest": f"{speeds.NOW_YEAR}-{max(MONTHS):02}", "corridors": corridors, "elsewhere": elsewhere}
    OUT.write_text(json.dumps(result, separators=(",", ":")).replace('},"', '},\n"') + "\n", "utf-8", newline="\n")
    for number, c in corridors.items():
        print(f"{number:2} {c['state']:18} {c['direction']:15} {c['before']:5.2f} -> {c['now']:5.2f} {(c['now'] / c['before'] - 1) * 100 if c['before'] else 0:+5.1f}%"
              f"  covered {c['covered']:.0%}{' partly' if c['partly'] else ''}  {c['trips_now']} trips",
              " ".join(f"{(m['now'] / m['before'] - 1) * 100:+.1f}" for m in c["months"].values()))
    for months in ("now", "test"):
        found = [c["direction"] if months == "now" else c["test"]["direction"] for c in corridors.values() if c["state"] == "ok" and c["test"]]
        print(months, {word: found.count(word) for word in ("faster", "slower", "no clear change")})
    for code, e in elsewhere.items():
        print(code, f"{e['before']:.2f} -> {e['now']:.2f} {(e['now'] / e['before'] - 1) * 100:+.1f}%", e["trips_now"], e["stretches"],
              " ".join(f"{(m['now'] / m['before'] - 1) * 100:+.1f}" for m in e["months"].values()))


if __name__ == "__main__":
    main()
