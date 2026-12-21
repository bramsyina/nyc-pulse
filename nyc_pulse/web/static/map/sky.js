// The clouds' logic: what's in the sky, where, and how dark (no map, no DOM,
// so the tests can run it in V8). clouds.js draws what this file decides.
//
//   Fair-weather clouds  from the forecast's own words ("Mostly Cloudy" is
//                        about 75% of the sky). They sit on a fixed, endless
//                        grid that drifts with the forecast wind, so everyone
//                        sees the same clouds and they never jump.
//   Rain and snow clouds right over the radar's wet cells, grouped into
//                        clouds about 3 km across. Heavier rain = a darker
//                        cloud and more streaks; snow = lilac with flakes.
//   Clear sky            no clouds at all.

// Same steps as the usual rain words (fields.js): light, moderate, heavy, violent (mm/h).
export const RAIN_LEVELS = [0.1, 2.5, 7.6, 50];
export const CLOUD_ALTITUDE_M = 520; // above nearly every roof
export const FAIR_GRID_M = 2400; // one possible fair-weather cloud per square this size
const GROUP_CELLS = 3; // radar cells (about 1 km) per rain cloud, each way
const DRIFT_BOOST = 6; // real wind is slow at map scale: clouds drift 6x faster, so you see them move
const MAX_FAIR_CLOUDS = 260;

// Meters around New York (good enough for a few dozen kilometers).
const LON0 = -73.95;
const LAT0 = 40.73;
const M_PER_DEG_LON = 111_320 * Math.cos((LAT0 * Math.PI) / 180);
const M_PER_DEG_LAT = 111_034;
export const toMeters = (lon, lat) => [(lon - LON0) * M_PER_DEG_LON, (lat - LAT0) * M_PER_DEG_LAT];
export const toLonLat = (x, y) => [LON0 + x / M_PER_DEG_LON, LAT0 + y / M_PER_DEG_LAT];

export function levelOf(rate) {
  let level = 0;
  for (let i = 0; i < RAIN_LEVELS.length; i++) if (rate >= RAIN_LEVELS[i]) level = i + 1;
  return level; // 0 dry, 1 light ... 4 violent
}

/** How much of the sky is cloudy (0-1), from one forecast hour's words. */
export function skyCover(hour) {
  if (!hour) return 0;
  const text = `${hour.text ?? ""}`.toLowerCase();
  const rules = [
    [["thunder", "rain", "showers", "drizzle", "snow", "sleet", "flurries", "freezing", "wintry"], 0.9],
    [["overcast"], 0.95],
    [["mostly cloudy"], 0.75],
    [["partly sunny"], 0.55],
    [["partly cloudy"], 0.4],
    [["fog", "haze", "mist", "smoke"], 0.5],
    [["mostly sunny", "mostly clear"], 0.2],
    [["cloudy"], 0.95],
    [["sunny", "clear", "fair"], 0],
  ];
  for (const [words, cover] of rules) if (words.some((word) => text.includes(word))) return cover;
  return { clear: 0, partly: 0.4, cloudy: 0.85, rain: 0.9, snow: 0.9, storm: 0.95, fog: 0.5 }[hour.condition] ?? 0.4;
}

/** Cloud drift in meters per second (east, north): with the wind, a little faster than life. */
export function windDrift(hour) {
  const from = hour?.wind_from ?? 270; // New York's usual westerly when NWS doesn't say
  const speed = Math.max(3, hour?.wind_mph ?? 6) * 0.447 * DRIFT_BOOST; // mph -> m/s
  const toward = ((from + 180) * Math.PI) / 180; // compass: 0 = north, 90 = east
  return [Math.sin(toward) * speed, Math.cos(toward) * speed];
}

// A fixed pseudo-random number (0-1) per grid cell, the same on every device.
export function cellRandom(i, j, salt = 0) {
  let h = (Math.imul(i | 0, 0x27d4eb2d) ^ Math.imul(j | 0, 0x165667b1) ^ Math.imul(salt + 1, 0x9e3779b1)) >>> 0;
  h = Math.imul(h ^ (h >>> 15), 0x85ebca6b) >>> 0;
  h = Math.imul(h ^ (h >>> 13), 0xc2b2ae35) >>> 0;
  return ((h ^ (h >>> 16)) >>> 0) / 4294967296;
}

/**
 * The fair-weather clouds in view. view: [west, south, east, north] in degrees;
 * seconds: the time (shared by everyone, so clouds stand in the same place on
 * every device). Returns [{x, y, size, seed}] in meters (toMeters) and size = radius.
 */
export function fairClouds(cover, view, seconds, drift) {
  if (!(cover > 0.02)) return [];
  const [x0, y0] = toMeters(view[0], view[1]);
  const [x1, y1] = toMeters(view[2], view[3]);
  // The grid moves with the wind: look at the part of it that is in view now.
  const dx = drift[0] * seconds;
  const dy = drift[1] * seconds;
  const margin = FAIR_GRID_M;
  const clouds = [];
  const i0 = Math.floor((x0 - dx - margin) / FAIR_GRID_M);
  const i1 = Math.floor((x1 - dx + margin) / FAIR_GRID_M);
  const j0 = Math.floor((y0 - dy - margin) / FAIR_GRID_M);
  const j1 = Math.floor((y1 - dy + margin) / FAIR_GRID_M);
  // Far out the view holds many cells: keep every k-th, so the count stays small.
  const k = Math.max(1, Math.ceil(Math.sqrt(((i1 - i0 + 1) * (j1 - j0 + 1)) / MAX_FAIR_CLOUDS)));
  for (let i = i0 - (((i0 % k) + k) % k); i <= i1; i += k) {
    for (let j = j0 - (((j0 % k) + k) % k); j <= j1; j += k) {
      if (cellRandom(i, j) >= cover) continue;
      const seed = cellRandom(i, j, 1);
      clouds.push({
        x: (i + 0.15 + 0.7 * cellRandom(i, j, 2)) * FAIR_GRID_M + dx,
        y: (j + 0.15 + 0.7 * cellRandom(i, j, 3)) * FAIR_GRID_M + dy,
        size: (420 + 520 * seed) * (0.8 + 0.4 * cover) * Math.min(k, 3) ** 0.5,
        seed,
      });
    }
  }
  return clouds;
}

/**
 * Rain and snow clouds over the radar's wet cells: [[lon, lat, rate, kind], ...]
 * with `step` degrees between cells. Returns [{x, y, size, level, snow, rate, seed}].
 */
export function rainClouds(cells, step) {
  if (!cells?.length) return [];
  const groups = new Map();
  for (const [lon, lat, rate, kind] of cells) {
    const i = Math.floor(Math.round(lon / step) / GROUP_CELLS);
    const j = Math.floor(Math.round(lat / step) / GROUP_CELLS);
    const key = `${i},${j}`;
    let group = groups.get(key);
    if (!group) groups.set(key, (group = { i, j, weight: 0, lon: 0, lat: 0, max: 0, snow: 0, count: 0 }));
    const w = Math.max(rate, 0.05);
    group.weight += w;
    group.lon += lon * w;
    group.lat += lat * w;
    group.max = Math.max(group.max, rate);
    group.snow += kind === "snow" ? w : 0;
    group.count += 1;
  }
  const clouds = [];
  for (const g of groups.values()) {
    const level = levelOf(g.max);
    if (!level) continue;
    const [cx, cy] = toMeters(g.lon / g.weight, g.lat / g.weight);
    // A little off the radar's grid, so a big storm doesn't look like rows of clouds.
    const spread = 1000 * GROUP_CELLS * step * 0.35 * 111;
    const x = cx + (cellRandom(g.i, g.j, 8) - 0.5) * spread;
    const y = cy + (cellRandom(g.i, g.j, 9) - 0.5) * spread;
    clouds.push({
      x, y,
      size: 250 + 115 * Math.sqrt(g.count), // radius; with gaps between them, so the city stays visible
      level,
      snow: g.snow > g.weight / 2,
      rate: Math.round(g.max * 10) / 10,
      seed: cellRandom(g.i, g.j, 7),
    });
  }
  return clouds;
}

/** How a cloud looks: shade 0 (white) to 1 (storm grey), and how much falls from it. */
export function cloudLook(cloud) {
  if (!cloud.level) return { shade: 0, fall: 0, snow: false };
  return {
    shade: cloud.snow ? 0.12 + 0.1 * cloud.level : [0, 0.32, 0.52, 0.72, 0.88][cloud.level],
    fall: [0, 0.25, 0.5, 0.78, 1][cloud.level], // density of rain streaks or flakes
    snow: cloud.snow,
  };
}

/** Clouds fade as you zoom in close, so they never stand in the way of what you tap. */
export function zoomFade(zoom) {
  if (zoom <= 14) return 1;
  if (zoom >= 16.5) return 0.18;
  return 1 - ((zoom - 14) / 2.5) * 0.82;
}

const CLEAR_OF_RAIN_M = 3200; // no white clouds in between the rain clouds: they'd hide the storm's shape

/** Everything clouds.js needs to draw, for one moment and view. */
export function skyScene({ hour, cells, step, view, seconds, zoom, stale }) {
  const cover = skyCover(hour);
  const drift = windDrift(hour);
  const rain = stale ? [] : rainClouds(cells, step); // old radar isn't shown as falling now
  // Under rain the fair clouds would only clutter: a lighter sky around the wet areas.
  const fair = fairClouds(rain.length ? Math.min(cover, 0.35) : cover, view, seconds, drift)
    .filter((c) => !rain.some((r) => Math.hypot(c.x - r.x, c.y - r.y) < CLEAR_OF_RAIN_M));
  const fade = zoomFade(zoom);
  return {
    fade,
    clouds: [
      ...fair.map((c) => ({ ...c, level: 0, snow: false, ...cloudLook({ level: 0 }) })),
      ...rain.map((c) => ({ ...c, ...cloudLook(c) })),
    ],
  };
}

/** Dev only (?dev&sky=clear|cloudy|rain|snow): pretend weather, to check the clouds' looks. */
export function demoWeather(kind, now = Date.now() / 1000) {
  const text = { clear: "Sunny", cloudy: "Mostly Cloudy", rain: "Rain", snow: "Snow" }[kind] ?? "Partly Cloudy";
  const cells = [];
  if (kind === "rain" || kind === "snow") {
    // A band of weather from light at the edges to violent in the middle, over Midtown and Brooklyn.
    for (let i = -14; i <= 14; i++) {
      for (let j = -9; j <= 9; j++) {
        const d = Math.hypot(i / 14, j / 9);
        if (d > 1) continue;
        const rate = Math.round(60 * (1 - d) ** 2.2 * 10) / 10;
        if (rate >= 0.1) cells.push([-73.97 + i * 0.01, 40.72 + j * 0.01, rate, kind]);
      }
    }
  }
  return {
    radar: { data_time: now, age_seconds: 60, stale: false, step: 0.01, coverage: 1, cells },
    hour: { text, condition: kind, wind_mph: 12, wind_from: 250, temp_f: kind === "snow" ? 30 : 50, day: true },
  };
}
