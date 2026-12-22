// Pure helpers for the weather layer (no map, no DOM), so tests can run them.
//
// The radar gives one number per 1 km cell: millimetres of rain (or melted
// snow) per hour. Drawn as squares that looks like a pixelated radar picture
// (our "radar" look). For smooth "fields" we treat the cell centers as the
// corners of a grid and, in each grid square, keep the part where the rain is
// at least a threshold, with edges placed where the rate crosses it (linear
// in between). This is the idea behind "marching squares" contour lines.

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

// The wet cells on a grid, separately for rain and for snow.
// cells: [[lon, lat, rate, kind], ...]; step: degrees between cells.
function grids(cells, step) {
  if (!cells.length) return null;
  const [lon0, lat0] = cells[0];
  const result = { lon0, lat0, step, rain: new Map(), snow: new Map(), rows: [Infinity, -Infinity], cols: [Infinity, -Infinity] };
  for (const [lon, lat, rate, kind] of cells) {
    const row = Math.round((lat - lat0) / step);
    const col = Math.round((lon - lon0) / step);
    result[SNOWY.has(kind) ? "snow" : "rain"].set(`${row},${col}`, rate);
    result.rows = [Math.min(result.rows[0], row), Math.max(result.rows[1], row)];
    result.cols = [Math.min(result.cols[0], col), Math.max(result.cols[1], col)];
  }
  return result;
}

// The part of one grid square where value >= threshold, as a polygon ring,
// or null. corners: [[lon, lat, value] x4] going around the square.
export function clipSquare(corners, threshold) {
  const ring = [];
  for (let i = 0; i < 4; i++) {
    const [x1, y1, v1] = corners[i];
    const [x2, y2, v2] = corners[(i + 1) % 4];
    const in1 = v1 >= threshold;
    if (in1) ring.push([x1, y1]);
    if (in1 !== v2 >= threshold) {
      const f = (threshold - v1) / (v2 - v1);
      ring.push([x1 + (x2 - x1) * f, y1 + (y2 - y1) * f]);
    }
  }
  if (ring.length < 3) return null;
  ring.push(ring[0]);
  return ring.map(([x, y]) => [Math.round(x * 1e5) / 1e5, Math.round(y * 1e5) / 1e5]);
}

// Smooth rain and snow fields: one polygon piece per grid square and level.
// Pieces of the same level fit together edge to edge.
export function rainFields(cells, step) {
  const features = [];
  const g = grids(cells, step);
  if (!g) return { type: "FeatureCollection", features };
  for (const kind of ["rain", "snow"]) {
    const values = g[kind];
    if (!values.size) continue;
    const value = (row, col) => values.get(`${row},${col}`) ?? 0;
    // One dry cell of margin all round, so every field closes.
    for (let row = g.rows[0] - 1; row <= g.rows[1]; row++) {
      for (let col = g.cols[0] - 1; col <= g.cols[1]; col++) {
        const corners = [[row, col], [row, col + 1], [row + 1, col + 1], [row + 1, col]].map(([r, c]) => [
          g.lon0 + c * step, g.lat0 + r * step, value(r, c),
        ]);
        const highest = Math.max(...corners.map((corner) => corner[2]));
        for (let level = 1; level <= RAIN_LEVELS.length; level++) {
          if (highest < RAIN_LEVELS[level - 1]) break;
          const ring = clipSquare(corners, RAIN_LEVELS[level - 1]);
          if (ring) features.push({ type: "Feature", properties: { level, kind }, geometry: { type: "Polygon", coordinates: [ring] } });
        }
      }
    }
  }
  return { type: "FeatureCollection", features };
}

// Plain radar squares and cell points (for the "radar" and "clouds" looks).
export function rainCells(cells, step) {
  const half = step / 2;
  const squares = [];
  const points = [];
  for (const [lon, lat, rate, kind] of cells) {
    const properties = { level: levelOf(rate), kind: SNOWY.has(kind) ? "snow" : "rain", rate };
    squares.push({ type: "Feature", properties, geometry: { type: "Polygon", coordinates: [[
      [lon - half, lat - half], [lon + half, lat - half], [lon + half, lat + half], [lon - half, lat + half], [lon - half, lat - half],
    ]] } });
    points.push({ type: "Feature", properties, geometry: { type: "Point", coordinates: [lon, lat] } });
  }
  return { squares: { type: "FeatureCollection", features: squares }, points: { type: "FeatureCollection", features: points } };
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
