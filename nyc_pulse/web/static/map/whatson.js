// What's on: the plain logic behind the event markers and the Tonight list.
// No map and no page in here, so tests/test_whatson.py can run it.

import { kmBetween, nearestArea } from "./fields.js";

export const RANGES = { today: "Today", tomorrow: "Tomorrow", weekend: "This weekend", all: "Next 14 days" };
const OVER_AFTER = 30 * 60; // seconds after the end that an event leaves the list
const UNKNOWN_LENGTH = 3 * 3600; // an event without an end time stays this long

// --- days ("2026-12-22", always the New York day) ------------------------------------

export function addDays(day, count) {
  const date = new Date(`${day}T12:00:00Z`);
  date.setUTCDate(date.getUTCDate() + count);
  return date.toISOString().slice(0, 10);
}

function weekday(day) {
  return new Date(`${day}T12:00:00Z`).getUTCDay(); // 0 = Sunday
}

/** The days a choice covers. "This weekend" on a Sunday is just that Sunday. */
export function daysOf(range, today, lastDay) {
  if (range === "today") return [today];
  if (range === "tomorrow") return [addDays(today, 1)];
  if (range === "weekend") {
    const dayNumber = weekday(today);
    if (dayNumber === 0) return [today];
    const saturday = addDays(today, 6 - dayNumber);
    return [saturday, addDays(saturday, 1)];
  }
  const days = [];
  for (let day = today; day <= lastDay; day = addDays(day, 1)) days.push(day);
  return days;
}

// --- choosing and sorting --------------------------------------------------------------

export function isOver(event, now) {
  if (event.end) return event.end + OVER_AFTER <= now;
  return Boolean(event.start) && event.start + UNKNOWN_LENGTH <= now;
}

export function pick(events, { range = "today", today, lastDay, now, category = "", borough = "" }) {
  const days = new Set(daysOf(range, today, lastDay));
  return events.filter((event) => days.has(event.day) && !isOver(event, now)
    && (!category || event.category === category) && (!borough || event.borough === borough));
}

/** A repeating event once: its first time, with "more" = how many days follow in the whole
    list, and "alsoAt" = later start times on that same day (two shows in one evening). */
export function oncePerSeries(events, all = events) {
  const days = new Map();
  for (const { series, day } of all) days.set(series, (days.get(series) ?? new Set()).add(day));
  const seen = new Set();
  return events.filter(({ series }) => !seen.has(series) && seen.add(series))
    .map((event) => ({
      ...event,
      more: [...(days.get(event.series) ?? [])].filter((day) => day > event.day).length,
      alsoAt: [...new Set(events.filter((e) => e.series === event.series && e.day === event.day && e.start > event.start).map((e) => e.start))].sort((a, b) => a - b),
    }));
}

/** Tonight first, then by time; events without a time and quiet ones come after. */
export function byTime(a, b) {
  const rank = (event) => [event.day, event.tonight ? 0 : 1, event.quiet ? 1 : 0, event.start ?? Infinity];
  const one = rank(a), other = rank(b);
  for (let i = 0; i < one.length; i++) if (one[i] !== other[i]) return one[i] < other[i] ? -1 : 1;
  return a.title < b.title ? -1 : 1;
}

/** Closest first; events we couldn't place go last. point = [lng, lat]. */
export function byDistance(events, point) {
  return events
    .map((event) => ({ ...event, km: event.lat == null ? null : kmBetween(point, [event.lon, event.lat]) }))
    .sort((a, b) => (a.km ?? Infinity) - (b.km ?? Infinity) || byTime(a, b));
}

// --- words ------------------------------------------------------------------------------

const clock = new Intl.DateTimeFormat("en-US", { timeZone: "America/New_York", hour: "numeric", minute: "2-digit" });

/** 1797976800 -> "5 PM", "5:30 PM" (New York time). */
export function timeText(seconds) {
  return clock.format(new Date(seconds * 1000)).replace(":00", "").replace("\u202f", " ");
}

const DAY_NAMES = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

export function dayText(event, today) {
  if (event.tonight) return "Tonight";
  if (event.day === today) return "Today";
  if (event.day === addDays(today, 1)) return "Tomorrow";
  return `${DAY_NAMES[weekday(event.day)]}, ${MONTHS[Number(event.day.slice(5, 7)) - 1]} ${Number(event.day.slice(8))}`;
}

/** "Tonight, 5 PM to 10 PM" / "On now, until 6 PM" / "Tomorrow, time not given". */
export function whenText(event, today, now) {
  if (!event.start) return `${dayText(event, today)}, time not given`;
  if (event.start <= now && event.end > now) return `On now, until ${timeText(event.end)}`;
  return `${dayText(event, today)}, ${timeText(event.start)}${event.end ? ` to ${timeText(event.end)}` : ""}`;
}

/** "also at 8:30 PM", "also at 2 PM and 8 PM"; "" when there's only one time that day. */
export function alsoText(event) {
  const times = (event.alsoAt ?? []).map(timeText);
  if (!times.length) return "";
  return `also at ${times.length > 1 ? `${times.slice(0, -1).join(", ")} and ` : ""}${times.at(-1)}`;
}

/** The LED sign underground: "TONIGHT 8 PM", "SAT 2 PM", "TONIGHT ×3". */
export function signText(events, today) {
  const first = [...events].sort(byTime)[0];
  const day = first.tonight ? "TONIGHT" : first.day === today ? "TODAY" : DAY_NAMES[weekday(first.day)].toUpperCase();
  if (events.length > 1) return `${day} ×${events.length}`;
  return first.start ? `${day} ${timeText(first.start)}` : day;
}

/** A friendly line when a choice has few events or none; null when there's plenty. */
export function quietNote(count, { range, filtered, tomorrowCount = 0 }) {
  if (count >= 5) return null;
  if (filtered) return count ? null : "Nothing matches these filters. Try another day, category or borough.";
  const day = { today: "today", tomorrow: "tomorrow", weekend: "this weekend", all: "in the next two weeks" }[range];
  const start = count ? `A quiet one: only ${count} ${count === 1 ? "event" : "events"} ${day} in the city's calendars.`
    : `Nothing ${range === "today" ? "more " : ""}${day} in the city's calendars.`;
  return range === "today" && tomorrowCount ? `${start} Tomorrow has ${tomorrowCount}.` : start;
}

// --- getting there ------------------------------------------------------------------------

/** The closest items to a point, at most maxKm away: [{item, km}]. at(item) = [lng, lat]. */
export function nearest(point, items, at, count, maxKm) {
  return items.map((item) => ({ item, km: kmBetween(point, at(item)) }))
    .filter(({ km }) => km <= maxKm).sort((a, b) => a.km - b.km).slice(0, count);
}

/** A walking estimate: streets are about 1.3 times the straight line, at 4.8 km an hour. */
export function walkMinutes(km) {
  return Math.max(1, Math.round((km * 1.3 * 60) / 4.8));
}

/** New York thinks in miles: 1.6 -> "1.0 mi", 30 -> "19 mi". */
export function milesText(km) {
  const miles = km / 1.609;
  return `${miles < 10 ? miles.toFixed(1) : Math.round(miles)} mi`;
}

/** The forecast hour an event starts in (or now, if it's already on), or null outside the forecast. */
export function forecastFor(event, areas, now) {
  if (!event.start || event.lat == null) return null;
  const moment = Math.max(event.start, now);
  const area = nearestArea((areas ?? []).filter((a) => a.hours.length && !a.stale), [event.lon, event.lat]);
  return area?.hours.find((hour) => hour.start <= moment && moment < hour.end) ?? null;
}

/** The next train for each line and direction: five times the same "6" says little. */
export function nextPerDirection(arrivals, count) {
  const seen = new Set();
  return arrivals.filter((train) => {
    const key = `${train.line}|${train.headsign}`;
    return !seen.has(key) && seen.add(key);
  }).slice(0, count);
}

const STATION_WITHIN_KM = 2.5;

/** Underground, events hang at their nearest station: one sign per station. An event with
    no station around (much of Staten Island) keeps its own spot. */
export function stationSigns(events, stations, today) {
  const signs = new Map();
  for (const event of events) {
    if (event.lat == null) continue;
    const point = [event.lon, event.lat];
    const close = nearest(point, stations, (s) => s.geometry.coordinates, 1, STATION_WITHIN_KM)[0];
    const key = close ? close.item.properties.id : `at-${event.id}`;
    if (!signs.has(key)) signs.set(key, { point: close ? close.item.geometry.coordinates : point, name: close?.item.properties.name ?? event.place, events: [] });
    signs.get(key).events.push(event);
  }
  return [...signs.values()].map((sign) => ({
    ...sign, text: signText(sign.events, today), tonight: sign.events.some((e) => e.tonight), quiet: sign.events.every((e) => e.quiet),
  }));
}
