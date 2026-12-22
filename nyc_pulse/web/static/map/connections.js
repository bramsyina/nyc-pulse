// Connections: when one layer of the map says something useful about another.
// Only the rules, no map and no page in here, so tests/test_connections.py can run them.
//
// We show facts next to each other and never claim that one causes the other.

import { intensityWord, kmBetween } from "./fields.js";
import { nearest, timeText } from "./whatson.js";

const WEATHER_WITHIN_KM = 1.5; // a radar cell is about 1 km
const BIKES_WITHIN_KM = 1.2; // about 20 minutes on foot
const EVENT_WITHIN_KM = 0.8; // about 13 minutes on foot
const ENDS_SOON = 90 * 60; // seconds

/** Which of these lines have a problem: worse than usual, or no trains for too long.
    When none of them runs at all right now, that's a problem for you too. Lines without
    live data never count: then we simply don't know. */
export function troubledLines(lineIds, statuses, flagged = []) {
  const known = lineIds.filter((id) => statuses[id]?.has_data);
  const troubled = lineIds.filter((id) => flagged.includes(id) || (known.includes(id) && (statuses[id].worse_than_usual || statuses[id].no_trains_too_long)));
  if (troubled.length) return troubled;
  const allStopped = lineIds.length > 0 && known.length === lineIds.length && known.every((id) => statuses[id].trains_running === 0);
  return allStopped ? known : [];
}

/** The closest bike stations that really have a bike: [{item, km}]. */
export function bikesNear(point, stations, count = 3) {
  return nearest(point, stations.filter((station) => station.bikes > 0), (s) => [s.lon, s.lat], count, BIKES_WITHIN_KM);
}

/** The subway station of one of these lines that's closest to a point, or null. */
export function closestStop(point, stops, lineIds) {
  const onLine = stops.filter((stop) => stop.properties.lines.some((id) => lineIds.includes(id)));
  return nearest(point, onLine, (s) => s.geometry.coordinates, 1, Infinity)[0]?.item ?? null;
}

const FALLING = { rain: "rain", snow: "snow", storm: "storms", hail: "hail" };

/** The heaviest rain or snow at any of these stops: {text: "Heavy snow", stop}, or null when
    nothing heavy falls there. The radar picture must be live; the caller checks that. */
export function heavyWeatherAt(stops, cells) {
  const heavy = cells.filter(([, , rate, kind]) => ["heavy", "violent"].includes(intensityWord(rate, kind))).sort((a, b) => b[2] - a[2]);
  for (const [lon, lat, rate, kind] of heavy) {
    const stop = nearest([lon, lat], stops, (s) => s.geometry.coordinates, 1, WEATHER_WITHIN_KM)[0]?.item;
    if (stop) {
      const word = intensityWord(rate, kind);
      return { text: `${word[0].toUpperCase()}${word.slice(1)} ${FALLING[kind] ?? "rain"}`, stop };
    }
  }
  return null;
}

/** The big event close by that ends soonest, within the next hour and a half, or null.
    Only with a real end time: a permit's hours also cover packing up, so those don't count. */
export function bigEventEnding(point, events, now) {
  return events
    .filter((e) => e.big && e.end && !e.permit_hours && e.lat != null && e.end > now && e.end - now <= ENDS_SOON)
    .filter((e) => kmBetween(point, [e.lon, e.lat]) <= EVENT_WITHIN_KM)
    .sort((a, b) => a.end - b.end)[0] ?? null;
}

/** "Event ends around 10 PM nearby". */
export function endingText(event) {
  return `Event ends around ${timeText(event.end)} nearby`;
}
