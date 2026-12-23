# What's still open

The project is finished: from now on it only gets fixes, no new layers. This is what we know is still open, on December 23, 2026.

[Back to the README](../README.md)

## Waiting for someone else

- **Pillow** has a known weakness without a fixed version yet. Why it doesn't affect us is in [SECURITY.md](../SECURITY.md). When a fix
  is out, Dependabot opens a pull request; then the exception in `ci.yml` can go too.
- **protobuf** is held at an old version by `nyct-gtfs`, the library that reads the MTA's feeds. Also explained in SECURITY.md.
- **More events:** access to Ticketmaster's API is requested, without an answer so far. The city's own events calendar needs a key and a
  look at its terms. Neither is built.

## Needs a look by hand now and then

- **Finished bus projects:** the site only says "finished" with a link to the city's own announcement. That list was last checked on
  December 23, 2026 (`FINISHED` in `scripts/build_corridors.py`).
- **The corridor comparison** stays August to November. New months from the state do appear in the charts by themselves. A new
  comparison, for example over a full year, is a choice to make once the data exists.
- **A copy of the backups:** they're made every night but live on the same server. Copy one to a PC sometimes
  ([DEPLOY.md, step 7](DEPLOY.md#7-backups)).

## Known limits

- **Corridors:** 7 have no official speed data and 5 are too early to tell. Many ends are read from the plan's map, typically 200 meters off.
  The biggest drops rest on the fewest trips. All doubts are in [BUSES.md](BUSES.md).
- **Our own "speed now"** was compared with the official data on one afternoon only, two days before Christmas.
- **Phones:** speed was measured in a phone-sized window on a fast PC, not on a real phone.
- **"Usual" at a bike station** only shows after a few weeks of history.
