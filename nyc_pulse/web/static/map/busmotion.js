// Where to draw one bus, frame by frame. Plain logic, no drawing, so
// tests/test_busmotion.py can run it.
//
// The server says, per bus: how many meters along its route it was, when that was, how fast
// it was going, and how far we may draw it before we hear from it again (never past its next
// stop). A position is already half a minute old when it arrives, so we drive on from there.
//
// The rules, learned from the mini trains:
// 1. A bus we see for the first time is put straight where it should be now. No gliding in.
// 2. It never drives backwards. If it turns out we drew it too far ahead, it waits.
// 3. It never passes `limit`: at the next stop it waits until the data says it left.
// 4. When it's behind, it catches up at a believable speed. Much too far off, or on another
//    trip: it fades in at its new place instead of racing across the map.

const DRIVE_ON_SECONDS = 75; // after this long without news we stop guessing further ahead
const SMOOTH_SECONDS = 2.5; // starts and stops gently
const CATCH_UP_MPS = 20; // 45 mph, a bus in a hurry...
const CATCH_UP_WITHIN = 15; // ...but don't stay behind longer than about this
const JUMP_AHEAD_M = 700;
const JUMP_BACK_M = 250;

export const FADE_FROM = 120; // seconds without news: it starts to fade...
export const GONE_AFTER = 300; // ...and here it's gone

/** How solid a bus looks, by the age of its position in seconds: 1 = fresh, 0 = gone. */
export function solidity(age) {
  return Math.min(1, Math.max(0, 1 - (age - FADE_FROM) / (GONE_AFTER - FADE_FROM)));
}

export class BusMotion {
  constructor() {
    this.shown = null; // meters along the route where it's drawn; null: not placed yet
    this.data = null;
  }

  /** New data: {trip, at, meters, speed, limit}. Returns true when the bus should start afresh
      at its new place. now: we compare with where it should be now, not where it was. */
  update(data, now) {
    if (this.data && data.trip === this.data.trip && data.at < this.data.at) return false; // an older answer came in late
    const sameTrip = this.shown !== null && data.trip === this.data.trip;
    this.data = data;
    const ahead = sameTrip ? this.target(now) - this.shown : Infinity;
    const jump = ahead > JUMP_AHEAD_M || ahead < -JUMP_BACK_M;
    if (jump) this.shown = null;
    return jump;
  }

  /** Where the bus should be at `now` (seconds), in meters. */
  target(now) {
    const { at, meters, speed, limit } = this.data;
    return Math.min(limit, meters + speed * Math.min(DRIVE_ON_SECONDS, Math.max(0, now - at)));
  }

  /** Move the drawn bus `dt` seconds on. Returns the meters to draw it at. */
  advance(now, dt) {
    const target = this.target(now);
    if (this.shown === null) this.shown = target; // rule 1
    const behind = target - this.shown;
    if (behind > 0) {
      const smooth = behind * (1 - Math.exp(-dt / SMOOTH_SECONDS));
      this.shown += Math.min(smooth, Math.max(CATCH_UP_MPS, behind / CATCH_UP_WITHIN) * dt);
    }
    return this.shown;
  }
}

/** A piece of road: points with the meters along the route at each one. */
export class Road {
  /**
   * steps: [lon, lat, step, step, ...] in 1/100,000 degrees (see buses_api.py);
   * from, to: meters along the route at both ends.
   */
  constructor(steps, from, to) {
    this.lon = [];
    this.lat = [];
    let lon = 0;
    let lat = 0;
    for (let i = 0; i < steps.length; i += 2) {
      lon += steps[i];
      lat += steps[i + 1];
      this.lon.push(lon / 1e5);
      this.lat.push(lat / 1e5);
    }
    const along = [0];
    for (let i = 1; i < this.lon.length; i++) {
      along.push(along[i - 1] + Math.hypot((this.lon[i] - this.lon[i - 1]) * 84_340, (this.lat[i] - this.lat[i - 1]) * 110_540));
    }
    const scale = (to - from) / (along[along.length - 1] || 1);
    this.along = along.map((m) => from + m * scale);
  }

  /** [lon, lat] at so many meters along the route; held at the ends. */
  at(meters) {
    const { along, lon, lat } = this;
    const last = along.length - 1;
    if (meters <= along[0] || last < 1) return [lon[0], lat[0]];
    if (meters >= along[last]) return [lon[last], lat[last]];
    let i = 1;
    while (along[i] < meters) i++;
    const t = (meters - along[i - 1]) / (along[i] - along[i - 1] || 1);
    return [lon[i - 1] + (lon[i] - lon[i - 1]) * t, lat[i - 1] + (lat[i] - lat[i - 1]) * t];
  }

  /** The way the road runs here, as [east, north] of length 1. Looks a bus length around, so
      a bus turns through a corner instead of snapping. Null when the road is only a point. */
  heading(meters, reach = 7) {
    const a = this.at(meters - reach);
    const b = this.at(meters + reach);
    const east = (b[0] - a[0]) * 84_340;
    const north = (b[1] - a[1]) * 110_540;
    const size = Math.hypot(east, north);
    return size < 0.5 ? null : [east / size, north / size];
  }
}

// --- which map squares to ask for (the same squares as nyc_pulse/buses/cells.py) ------------

export function squareOf(lon, lat, zoom) {
  const n = 2 ** zoom;
  const y = (1 - Math.asinh(Math.tan((lat * Math.PI) / 180)) / Math.PI) / 2;
  return [Math.floor(((lon + 180) / 360) * n), Math.floor(y * n)];
}

/** The squares these points fall in, the most important (first) points first, at most `most`. */
export function squaresFor(points, zoom, most) {
  const found = new Set();
  for (const [lon, lat] of points) {
    found.add(squareOf(lon, lat, zoom).join("/"));
    if (found.size === most) break;
  }
  return [...found];
}

/** "just now", "45 seconds old", "3 minutes old": the age of a position or feed. */
export function ageText(seconds) {
  if (seconds < 90) return `${Math.max(0, Math.round(seconds / 5) * 5)} seconds old`;
  const minutes = Math.round(seconds / 60);
  return `${minutes} minutes old`;
}

/** The small line under the map, or null while the buses are less than a minute behind. */
export function busAgeNote(age, notLive) {
  if (age === null || age <= 60) return null;
  const text = age < 120 ? `${Math.round(age)} SEC` : `${Math.round(age / 60)} MIN`;
  return `BUSES ${text} BEHIND${notLive ? " · NOT LIVE" : ""}`;
}

/** "now", "4 min", or by position: "next stop", "3 stops away". */
export function whenAtStop({ time, stops_away: away }, now) {
  if (time) {
    const minutes = Math.round((time - now) / 60);
    return minutes <= 0 ? "now" : `${minutes} min`;
  }
  if (away == null) return "";
  return away === 0 ? "next stop" : `${away} ${away === 1 ? "stop" : "stops"} away`;
}

/** The stops worth showing near a point: the closest ones, but not a third one with the very
    same routes (a crossing often has four). stops: [{routes, km, ...}], closest first. */
export function usefulStops(stops, count = 3) {
  const seen = new Map();
  const picked = [];
  for (const stop of stops) {
    const key = stop.routes.join();
    const times = seen.get(key) ?? 0;
    if (times >= 2) continue;
    seen.set(key, times + 1);
    picked.push(stop);
    if (picked.length === count) break;
  }
  return picked;
}
