// Where to draw one mini train, frame by frame. Plain logic, no drawing, so
// tests/test_motion.py can run it.
//
// The server says, per train, which leg it is on (from one station to the
// next) and when it left and reaches the other end. That estimate jumps around
// a little: the MTA data changes once a minute, an arrival gets pushed later,
// now and then the feed even puts a train back one station. Drawn as is,
// trains would leap ahead and slide backwards. So we keep, per train:
//
// - legs: the last few legs it drove, in order ("A05>A03", "A03>A02");
// - shown: how far along those legs we draw it, as leg index + fraction.
//
// Three rules:
// 1. A train we see for the first time is put straight at its estimate.
// 2. A train never goes past its next station before the data says it left
//    (the fraction stops at 1), and never moves backwards: if the estimate
//    falls behind what we already drew, the train waits until it catches up.
// 3. When fresh data puts it further ahead, it catches up at a believable
//    speed instead of leaping (at most 60 m/s, unless that would take longer
//    than 15 s), then runs exactly at its estimate again. If the data skipped
//    one leg (the train passed a station between two updates), it drives
//    that leg too.
//
// Anything else (rerouted, or a long gap in data) is a jump: trains.js fades
// the train in at its new place rather than sliding it across the map.

export const CATCH_UP_METERS_PER_SECOND = 60; // a hurrying train, not a teleport
export const CATCH_UP_WITHIN_SECONDS = 15; // ...but don't stay behind longer than this
const CATCH_UP_SMOOTHING_SECONDS = 1; // the last bit of the gap closes gently
const KEEP_LEGS = 3; // legs remembered per train

/** How far along a leg (0..1) a train is at `now`; 1 means "at the next station". */
export function runFraction(departs, arrives, now) {
  const span = Math.max(1, arrives - departs);
  return Math.min(1, Math.max(0, (now - departs) / span));
}

/** Trains speed up out of a station and slow down into the next one. */
export function easeRun(fraction) {
  const smooth = fraction * fraction * (3 - 2 * fraction);
  return 0.35 * fraction + 0.65 * smooth;
}

export class Motion {
  /**
   * track.hasLeg("A>B"): is there drawn track for that leg?
   * track.meters("A>B"): how long is it?
   */
  constructor(track = { hasLeg: () => false, meters: () => 1000 }) {
    this.track = track;
    this.started = false;
    this.legs = []; // ["A05>A03", "A03>A02"]
    this.leg = null; // the leg the data says the train is on now
    this.station = null; // the station it's heading to
    this.departs = 0;
    this.arrives = 0;
    this.shown = null; // leg index + eased fraction; null: not placed on a leg
    this.lag = 0; // how far (in legs) the drawn train is behind its estimate
    this.lagStart = 0; // ...when the latest data arrived
    this.fresh = false; // new data since the last frame: measure the lag again
  }

  /**
   * New estimate from the server. `leg` is "from>to", or null when we only
   * know the station it's heading to. Returns true when the train should
   * jump instead of glide (first sighting, or a place that doesn't follow on).
   */
  update(leg, departs, arrives, station) {
    const wasAtStation = this.started && this.leg === null ? this.station : null;
    const sameStationOnly = leg === null && wasAtStation === station;
    this.started = true;
    Object.assign(this, { leg, departs, arrives, station, fresh: true });
    if (leg === null) {
      this.legs = [];
      this.shown = null;
      return !sameStationOnly;
    }
    if (this.legs.includes(leg)) return false; // same leg, or the data went back one: hold
    const last = this.legs[this.legs.length - 1];
    const from = leg.split(">")[0];
    const lastTo = last?.split(">")[1];
    const skipped = `${lastTo}>${from}`;
    if (last && (lastTo === from || this.track.hasLeg(skipped))) {
      if (lastTo !== from) this.legs.push(skipped); // the leg the data skipped
      this.legs.push(leg); // moving on
      while (this.legs.length > KEEP_LEGS) {
        this.legs.shift();
        this.shown = Math.max(0, this.shown - 1);
      }
      return false;
    }
    if (wasAtStation !== null && wasAtStation === from) {
      // It was waiting at this station (often a terminal) and now drives off.
      this.legs = [leg];
      this.shown = 0;
      return false;
    }
    // First sighting, or somewhere unrelated (rerouted, or a long gap in data): jump.
    this.legs = [leg];
    this.shown = null;
    return true;
  }

  /** Where the data says the train is now, as leg index + eased fraction. */
  target(now) {
    return this.legs.indexOf(this.leg) + easeRun(runFraction(this.departs, this.arrives, now));
  }

  /**
   * Move the drawn train `dt` seconds forward in time. Returns the leg to draw
   * it on and the (eased) fraction along that leg, or null for no leg.
   */
  advance(now, dt) {
    if (this.leg === null) return null;
    const target = this.target(now);
    if (this.shown === null) {
      this.shown = target; // rule 1: no glide on first sight
      this.lag = 0;
    } else {
      if (this.fresh) this.lag = this.lagStart = Math.max(0, target - this.shown);
      if (this.lag > 0) {
        // Rule 3: close the gap, gently at the end, never faster than the limit.
        const legMeters = Math.max(1, this.track.meters(this.legs[Math.floor(this.shown)] ?? this.leg));
        const limit = Math.max(CATCH_UP_METERS_PER_SECOND / legMeters, this.lagStart / CATCH_UP_WITHIN_SECONDS);
        const smooth = this.lag * (1 - Math.exp(-dt / CATCH_UP_SMOOTHING_SECONDS));
        this.lag = Math.max(0, this.lag - Math.min(smooth + 0.002 * dt, limit * dt));
      }
      // Rule 2: never back. If the estimate fell behind (target < shown), wait.
      this.shown = Math.max(this.shown, target - this.lag);
    }
    this.fresh = false;
    const index = Math.min(this.legs.length - 1, Math.floor(this.shown));
    return { leg: this.legs[index], fraction: Math.min(1, this.shown - index) };
  }
}
