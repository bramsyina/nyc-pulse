// The weather's logic at street level: where it's shady, where it rains or snows and
// how hard (no map, no DOM, so the tests can run it in V8). skylayer.js draws what this
// file decides.
//
//   Shadows     from the forecast's own words ("Mostly Cloudy" is about 75% of the sky):
//               soft patches of shade that drift over the city with the forecast wind.
//               A clear sky has none.
//   Wet areas   from the radar's wet cells, smoothed so you never see the 1 km squares.
//               Harder rain = a little darker, and more and faster rain. Snow = lighter.
//
// Nothing here has a shape of its own: the city is always the star.

// Same steps as the usual rain words (fields.js): light, moderate, heavy, violent (mm/h).
export const RAIN_LEVELS = [0.1, 2.5, 7.6, 50];
// Snow counts as heavy much sooner (measured as melted water); the last step only makes it a bit fuller.
export const SNOW_LEVELS = [0.1, 1, 5, 20];
const DRIFT_BOOST = 6; // real wind is slow at map scale: shadows drift 6x faster, so you see them move

/** The level, without jumps in between: 0 = dry, 1 = just light, 2.5 = halfway moderate, 4 = violent (and never more). */
export function smoothLevel(rate, snow = false) {
  const steps = snow ? SNOW_LEVELS : RAIN_LEVELS;
  if (!(rate >= steps[0])) return 0;
  for (let i = 1; i < steps.length; i++) {
    if (rate < steps[i]) return i + Math.log(rate / steps[i - 1]) / Math.log(steps[i] / steps[i - 1]);
  }
  return steps.length;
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

/** How fast the shadows drift, in meters per second (east, north): with the wind, a little faster than life. */
export function windDrift(hour) {
  const from = hour?.wind_from ?? 270; // New York's usual westerly when NWS doesn't say
  const speed = Math.max(3, hour?.wind_mph ?? 6) * 0.447 * DRIFT_BOOST; // mph -> m/s
  const toward = ((from + 180) * Math.PI) / 180; // compass: 0 = north, 90 = east
  return [Math.sin(toward) * speed, Math.cos(toward) * speed];
}

/** How far the rain leans on the screen (sideways per pixel down): always slightly, and the way the wind blows. */
export function rainLean(drift, bearing) {
  const turn = (bearing * Math.PI) / 180;
  const acrossScreen = (drift[0] * Math.cos(turn) - drift[1] * Math.sin(turn)) / (Math.hypot(...drift) || 1); // -1 left ... 1 right
  return 0.26 * Math.max(-1, Math.min(1, acrossScreen * 2.5));
}

// A fixed pseudo-random number (0-1) per grid cell, the same on every device.
export function cellRandom(i, j, salt = 0) {
  let h = (Math.imul(i | 0, 0x27d4eb2d) ^ Math.imul(j | 0, 0x165667b1) ^ Math.imul(salt + 1, 0x9e3779b1)) >>> 0;
  h = Math.imul(h ^ (h >>> 15), 0x85ebca6b) >>> 0;
  h = Math.imul(h ^ (h >>> 13), 0xc2b2ae35) >>> 0;
  return ((h ^ (h >>> 16)) >>> 0) / 4294967296;
}

/**
 * How much of the city lies in shade (0-1). Never a full blanket, also under an overcast
 * sky: a few light patches say "cloudy" and keep the city bright. While it rains somewhere
 * the shade around it stays light, so the wet area stands out.
 */
export function shadeAmount(cover, raining = false) {
  if (!(cover > 0.02)) return 0;
  return 0.12 + 0.33 * Math.min(cover, raining ? 0.35 : 1);
}

// The shadows are two soft noise pictures of different sizes laid over each other, so the
// pattern never repeats on the map. This is how much each one counts.
export const SHADE_MIX = [0.65, 0.35];

/** From which value of that mixed noise (0-1) the shade starts, so that `amount` of the city lies in it. */
export function shadeFrom(amount) {
  const [big, small] = SHADE_MIX;
  if (amount <= 0) return 2; // nowhere
  return amount < small / (2 * big) ? 1 - Math.sqrt(2 * big * small * amount) : 1 - small / 2 - big * amount;
}

/** The wet cells to draw. An old radar picture has none: we'd rather show no rain than old rain. */
export function cellsToDraw(radar) {
  return !radar || radar.stale ? [] : (radar.cells ?? []).filter((cell) => cell[2] >= RAIN_LEVELS[0]);
}

/**
 * How a level of rain or snow looks: how dark (or for snow: how much lighter) the city gets, and how much falls (0-1).
 * Light rain hardly touches the colors of the buildings and parks; you see the level mostly in how much falls, and how fast.
 */
export function fallLook(level, snow = false) {
  const at = (steps) => {
    const i = Math.min(3, Math.max(0, Math.floor(level)));
    return steps[i] + (steps[i + 1] - steps[i]) * Math.min(1, Math.max(0, level - i));
  };
  return snow ? { tint: at([0, 0.035, 0.05, 0.09, 0.16]), fall: at([0, 0.32, 0.5, 0.72, 1]) }
    : { tint: at([0, 0.04, 0.065, 0.14, 0.25]), fall: at([0, 0.25, 0.42, 0.66, 1]) };
}

const FINER = 2; // points per radar cell, each way (skylayer.js smooths what's in between)
const REACH = 2; // how many cells away a wet cell can still count a little
const SOFTNESS = 0.6; // of a cell

/**
 * The radar's wet cells ([[lon, lat, mm per hour, kind], ...], `step` degrees apart) as one soft picture:
 * {west, south, east, north, width, height, data}, with four numbers (0-255) per point, rows from south to north:
 *   how much of the surroundings is wet; the tint and the fall of fallLook(); how much of it is snow.
 * The last three are averages times "wet": divide by wet to get them back.
 */
export function wetField(cells, step) {
  if (!cells.length) return null;
  const [lon0, lat0] = cells[0];
  const placed = cells.map(([lon, lat, rate, kind]) => {
    const snow = kind === "snow";
    const { tint, fall } = fallLook(smoothLevel(rate, snow), snow);
    return { col: Math.round((lon - lon0) / step), row: Math.round((lat - lat0) / step), values: [1, tint, fall, snow ? 1 : 0] };
  });
  let [col0, col1, row0, row1] = [Infinity, -Infinity, Infinity, -Infinity];
  for (const { col, row } of placed) {
    col0 = Math.min(col0, col); col1 = Math.max(col1, col);
    row0 = Math.min(row0, row); row1 = Math.max(row1, row);
  }
  const edge = REACH + 1;
  const width = (col1 - col0 + 1 + 2 * edge) * FINER;
  const height = (row1 - row0 + 1 + 2 * edge) * FINER;
  // One cell's share of the points around it: a soft bump, the same for every cell.
  const bump = [];
  let whole = 0;
  for (let y = -REACH * FINER; y < (REACH + 1) * FINER; y++) {
    for (let x = -REACH * FINER; x < (REACH + 1) * FINER; x++) {
      const distance = Math.hypot((x + 0.5) / FINER - 0.5, (y + 0.5) / FINER - 0.5);
      const weight = distance < REACH ? Math.exp(-(distance ** 2) / (2 * SOFTNESS ** 2)) : 0;
      if (weight) bump.push([x, y, weight]);
      whole += weight / FINER ** 2;
    }
  }
  const sums = new Float32Array(width * height * 4);
  for (const { col, row, values } of placed) {
    const x0 = (col - col0 + edge) * FINER;
    const y0 = (row - row0 + edge) * FINER;
    for (const [x, y, weight] of bump) {
      const at = ((y0 + y) * width + x0 + x) * 4;
      for (let n = 0; n < 4; n++) sums[at + n] += weight * values[n];
    }
  }
  const data = Uint8Array.from(sums, (sum) => Math.round(255 * Math.min(1, sum / whole)));
  const west = lon0 + (col0 - edge - 0.5) * step;
  const south = lat0 + (row0 - edge - 0.5) * step;
  return { west, south, east: west + (width / FINER) * step, north: south + (height / FINER) * step, width, height, data };
}

/** From here on (part of the surroundings that is wet) it rains on the map, and from the second number at full strength. */
export const RAINS_FROM = [0.2, 0.4];

const NOISE_CELLS = [4, 8, 16, 32]; // soft bumps across one tile, from big to small

/**
 * A square tile of soft, irregular noise that repeats without a seam, two different ones in one: [a, b, a, b, ...] (0-255).
 * The numbers are spread evenly, so "above 70%" is always 30% of the tile. Made from cellRandom, so it's the same on every device.
 */
export function noiseTile(size) {
  const tile = new Uint8Array(size * size * 2);
  for (let channel = 0; channel < 2; channel++) {
    const values = new Float32Array(size * size);
    NOISE_CELLS.forEach((cells, octave) => {
      const strength = 0.5 ** octave;
      const turns = Array.from({ length: cells * cells }, (_, n) => 2 * Math.PI * cellRandom(n % cells, Math.floor(n / cells), 20 + octave + 10 * channel));
      const [cos, sin] = [turns.map(Math.cos), turns.map(Math.sin)];
      const slope = (i, j, x, y) => {
        const n = (j % cells) * cells + (i % cells);
        return cos[n] * x + sin[n] * y;
      };
      const ease = (t) => t * t * t * (t * (t * 6 - 15) + 10);
      for (let py = 0; py < size; py++) {
        const y = (py / size) * cells;
        const j = Math.floor(y);
        const fy = y - j;
        for (let px = 0; px < size; px++) {
          const x = (px / size) * cells;
          const i = Math.floor(x);
          const fx = x - i;
          const low = slope(i, j, fx, fy) + (slope(i + 1, j, fx - 1, fy) - slope(i, j, fx, fy)) * ease(fx);
          const high = slope(i, j + 1, fx, fy - 1) + (slope(i + 1, j + 1, fx - 1, fy - 1) - slope(i, j + 1, fx, fy - 1)) * ease(fx);
          values[py * size + px] += strength * (low + (high - low) * ease(fy));
        }
      }
    });
    const sorted = Float32Array.from(values).sort();
    // The rank of each value among all of them, found through 256 steps.
    const steps = Array.from({ length: 255 }, (_, n) => sorted[Math.floor(((n + 1) / 256) * sorted.length)]);
    for (let n = 0; n < values.length; n++) {
      let [from, to] = [0, 255];
      while (from < to) {
        const middle = (from + to) >> 1;
        if (values[n] >= steps[middle]) from = middle + 1;
        else to = middle;
      }
      tile[n * 2 + channel] = from;
    }
  }
  return tile;
}

/** Dev only (?dev&sky=clear|cloudy|rain|snow): pretend weather, to check the looks. */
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
