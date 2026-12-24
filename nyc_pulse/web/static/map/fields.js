// Pure helpers for the weather (no map, no DOM), so tests can run them: the words for
// how hard it falls, which forecast area is closest, and how old a radar picture is.
// The radar gives one number per 1 km cell: millimeters of rain (or melted snow) per hour.

export const RAIN_LEVELS = [0.1, 2.5, 7.6, 50]; // light, moderate, heavy, violent (mm/h)
export const SNOWY = new Set(["snow"]);
// Snow, measured as melted water, counts as heavy much sooner than rain does
// (WMO Guide No. 8, volume I, chapter 14: 1 and 5 mm/h).
const SNOW_WORD_LEVELS = [0.1, 1, 5];

export function levelOf(rate) {
  let level = 0;
  for (let i = 0; i < RAIN_LEVELS.length; i++) if (rate >= RAIN_LEVELS[i]) level = i + 1;
  return level; // 0 = dry, 1 = light ... 4 = violent
}

export function intensityWord(rate, kind = "rain") {
  const level = SNOWY.has(kind) ? SNOW_WORD_LEVELS.filter((from) => rate >= from).length : levelOf(rate);
  return ["dry", "light", "moderate", "heavy", "violent"][level];
}

// Distance in km between two [lon, lat] points (flat-earth: fine within a city).
export function kmBetween([lon1, lat1], [lon2, lat2]) {
  const x = (lon2 - lon1) * 111.32 * Math.cos(((lat1 + lat2) / 2) * (Math.PI / 180));
  const y = (lat2 - lat1) * 110.54;
  return Math.hypot(x, y);
}

// The forecast area closest to a point (each area may list a few "centers").
export function nearestArea(areas, point) {
  let best = null;
  for (const area of areas) {
    for (const center of area.centers ?? [[area.lon, area.lat]]) {
      const km = kmBetween(point, center);
      if (!best || km < best.km) best = { area, km };
    }
  }
  return best?.area ?? null;
}

// What's falling here right now: the wettest cell within `km`, or null.
export function rainHere(cells, point, km = 1.5) {
  let best = null;
  for (const [lon, lat, rate, kind] of cells) {
    if (kmBetween(point, [lon, lat]) <= km && (!best || rate > best.rate)) best = { rate, kind };
  }
  return best;
}

// "just now", "3 min ago", "2 h ago".
export function agoText(seconds) {
  if (seconds == null) return "time unknown";
  if (seconds < 60) return "just now";
  const minutes = Math.round(seconds / 60);
  if (minutes < 60) return `${minutes} min ago`;
  return `${Math.round(minutes / 60)} h ago`;
}

// "23 min old" for data that's too old to call live.
export function oldText(seconds) {
  const minutes = Math.round((seconds ?? 0) / 60);
  return minutes < 90 ? `${minutes} min old` : `${Math.round(minutes / 60)} h old`;
}
