// Weather on the map: rain and snow fields at street level, and a weather chip
// in both worlds (underground it's a small "above ground" sign).
//
// /api/weather/now every 2 minutes: the radar's wet cells (NOAA MRMS, about
// 1 km) and each area's next hours (National Weather Service).
//
// Three looks (?look=glossy|clouds|radar):
//   glossy  smooth fields tinting the streets, plus a floating glassy layer
//           whose height and depth grow with the intensity (default)
//   clouds  soft cloud blobs over the rain
//   radar   the radar's own squares, as a plain tint
// GFX Low keeps it simple: only the flat fields.

import { agoText, intensityWord, nearestArea, oldText, rainCells, rainFields, rainHere } from "./fields.js";
import { conditionWord, weatherIcon } from "./icons.js";

export const WEATHER_CREDIT = "Radar: NOAA MRMS · Forecast: National Weather Service. Not affiliated.";
const EMPTY = { type: "FeatureCollection", features: [] };

// Light to violent. Rain: aqua to deep blue to violet. Snow: periwinkle to lilac.
const RAIN_COLORS = ["#7fdcff", "#2aa8ff", "#2f5fe8", "#9a3dff"];
const SNOW_COLORS = ["#c9d2ff", "#a9b4ff", "#8c8cff", "#b06bff"];
const LEVEL_COLOR = [
  "case", ["==", ["get", "kind"], "snow"],
  ["match", ["get", "level"], 1, SNOW_COLORS[0], 2, SNOW_COLORS[1], 3, SNOW_COLORS[2], SNOW_COLORS[3]],
  ["match", ["get", "level"], 1, RAIN_COLORS[0], 2, RAIN_COLORS[1], 3, RAIN_COLORS[2], RAIN_COLORS[3]],
];
export const LEGEND = [
  ["light", RAIN_COLORS[0]], ["moderate", RAIN_COLORS[1]], ["heavy", RAIN_COLORS[2]], ["violent", RAIN_COLORS[3]],
];

const STYLE_LAYERS = {
  glossy: ["st-rain-ground", "st-rain-deck"],
  clouds: ["st-rain-clouds"],
  radar: ["st-rain-squares"],
};
const LOW_LAYERS = { glossy: ["st-rain-ground"], clouds: ["st-rain-ground"], radar: ["st-rain-squares"] };
const ALL_LAYERS = ["st-rain-ground", "st-rain-deck", "st-rain-clouds", "st-rain-squares"];

const nyHour = new Intl.DateTimeFormat("en-US", { timeZone: "America/New_York", hour: "numeric" });
export const hourLabel = (seconds) => nyHour.format(new Date(seconds * 1000)).replace(" ", "\u202f");

function opacities(stale) {
  const f = stale ? 0.4 : 1;
  return {
    "st-rain-ground": ["fill-opacity", 0.24 * f],
    "st-rain-deck": ["fill-extrusion-opacity", 0.3 * f],
    "st-rain-clouds": ["heatmap-opacity", 0.75 * f],
    "st-rain-squares": ["fill-opacity", 0.36 * f],
  };
}

function el(tag, attributes = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attributes)) {
    if (key === "class") node.className = value;
    else if (key === "text") node.textContent = value;
    else node.setAttribute(key, value);
  }
  for (const child of children) if (child) node.append(child);
  return node;
}

export class Weather {
  constructor(map, { getJSON, groundBefore, deckBefore, chip, onUpdate }) {
    this.map = map;
    this.getJSON = getJSON;
    this.chip = chip;
    this.onUpdate = onUpdate;
    this.data = null;
    this.timer = null;
    this.stale = false;
    this.settings = { world: "underground", style: "glossy", graphics: "high" };

    for (const id of ["rain-fields", "rain-squares", "rain-points"]) {
      map.addSource(id, { type: "geojson", data: EMPTY, attribution: WEATHER_CREDIT });
    }
    const hidden = { visibility: "none" };
    map.addLayer({
      id: "st-rain-ground", type: "fill", source: "rain-fields", layout: hidden,
      // Pieces of one level meet edge to edge; without antialiasing their shared
      // edges don't show as faint lines.
      paint: { "fill-color": LEVEL_COLOR, "fill-opacity": 0.24, "fill-antialias": false },
    }, groundBefore);
    map.addLayer({
      id: "st-rain-squares", type: "fill", source: "rain-squares", layout: hidden,
      paint: { "fill-color": LEVEL_COLOR, "fill-opacity": 0.36, "fill-antialias": false },
    }, groundBefore);
    map.addLayer({
      id: "st-rain-deck", type: "fill-extrusion", source: "rain-fields", layout: hidden,
      paint: {
        "fill-extrusion-color": LEVEL_COLOR,
        "fill-extrusion-base": 260,
        "fill-extrusion-height": ["+", 270, ["*", 55, ["get", "level"]]],
        "fill-extrusion-opacity": 0.3,
        "fill-extrusion-vertical-gradient": true,
      },
    }, deckBefore);
    map.addLayer({
      id: "st-rain-clouds", type: "heatmap", source: "rain-points", layout: hidden,
      paint: {
        "heatmap-weight": ["min", 1, ["+", 0.35, ["/", ["get", "rate"], 12]]],
        // About one radar cell (1.1 km) across, at every zoom.
        "heatmap-radius": ["interpolate", ["exponential", 2], ["zoom"], 11, 16, 14, 128, 17.5, 1450],
        "heatmap-intensity": 0.8,
        "heatmap-color": ["interpolate", ["linear"], ["heatmap-density"],
          0, "rgba(255, 255, 255, 0)", 0.2, "rgba(255, 255, 255, 0.55)", 0.5, "rgba(214, 226, 240, 0.85)",
          0.8, "rgba(150, 168, 200, 0.95)", 1, "rgba(98, 110, 160, 1)"],
        "heatmap-opacity": 0.75,
      },
    }, deckBefore);
  }

  configure({ world, style, graphics }) {
    Object.assign(this.settings, Object.fromEntries(Object.entries({ world, style, graphics }).filter(([, v]) => v)));
    const { style: look } = this.settings;
    const wanted = new Set(this.settings.world === "street"
      ? (this.settings.graphics === "low" ? LOW_LAYERS : STYLE_LAYERS)[look] : []);
    for (const id of ALL_LAYERS) this.map.setLayoutProperty(id, "visibility", wanted.has(id) ? "visible" : "none");
    this.draw();
    this.updateChip();
  }

  async refresh() {
    clearTimeout(this.timer);
    if (document.hidden) return;
    try {
      this.data = await this.getJSON("/api/weather/now");
      this.draw();
    } catch {
      /* keep the last weather; try again later */
    }
    this.updateChip();
    this.timer = setTimeout(() => this.refresh(), 120_000);
  }

  pause() {
    clearTimeout(this.timer);
  }

  get radar() {
    return this.data?.radar ?? null;
  }

  // Put the radar on the map in the shapes the current look needs.
  draw() {
    const radar = this.radar;
    const cells = radar?.cells ?? [];
    const street = this.settings.world === "street";
    const needs = new Set(street ? (this.settings.graphics === "low" ? LOW_LAYERS : STYLE_LAYERS)[this.settings.style] : []);
    const fields = needs.has("st-rain-ground") || needs.has("st-rain-deck");
    const { squares, points } = needs.has("st-rain-squares") || needs.has("st-rain-clouds")
      ? rainCells(cells, radar?.step ?? 0.01) : { squares: EMPTY, points: EMPTY };
    this.map.getSource("rain-fields").setData(fields ? rainFields(cells, radar?.step ?? 0.01) : EMPTY);
    this.map.getSource("rain-squares").setData(needs.has("st-rain-squares") ? squares : EMPTY);
    this.map.getSource("rain-points").setData(needs.has("st-rain-clouds") ? points : EMPTY);

    const stale = !radar || radar.stale;
    if (stale !== this.stale) {
      this.stale = stale;
      for (const [id, [property, value]] of Object.entries(opacities(stale))) this.map.setPaintProperty(id, property, value);
    }
    this.onUpdate?.({
      wet: cells.length > 0,
      age: radar?.age_seconds ?? null,
      stale: Boolean(radar?.stale),
      missing: !radar,
      ago: agoText(radar?.age_seconds),
      old: oldText(radar?.age_seconds),
    });
  }

  // The weather where the map is looking.
  here() {
    if (!this.data) return null;
    const { lng, lat } = this.map.getCenter();
    const point = [lng, lat];
    const area = nearestArea(this.data.areas.filter((a) => a.hours.length), point);
    const radar = this.radar;
    const falling = radar && !radar.stale ? rainHere(radar.cells, point) : null;
    return { area, falling, now: area?.hours[0] ?? null };
  }

  updateChip() {
    const chip = this.chip;
    const here = this.here();
    if (!here || (!here.now && !here.falling)) {
      chip.hidden = true;
      return;
    }
    const { area, falling, now } = here;
    let condition = now?.condition ?? "cloudy";
    let word = now ? conditionWord(condition, now.day) : "";
    if (falling) {
      // The radar knows better than the forecast what's falling right now.
      condition = falling.kind === "snow" ? "snow" : falling.kind === "rain" ? "rain" : "storm";
      const what = { rain: "rain", snow: "snow", storm: "storms", hail: "hail" }[falling.kind] ?? "rain";
      word = `${intensityWord(falling.rate)} ${what} now`.replace(/^./, (c) => c.toUpperCase());
    }
    const underground = this.settings.world === "underground";
    const temp = now ? `${now.temp_f}°` : "";
    const hours = underground ? null : el("span", { class: "sky-hours" },
      ...(area?.hours.slice(1, 5) ?? []).map((hour) => el("span", { class: "sky-hour" },
        el("span", { class: "sky-hour-time", text: hourLabel(hour.start) }),
        weatherIcon(hour.condition, hour.day),
        el("span", { text: `${hour.temp_f}°` }))));
    const parts = [
      el("span", { class: "sky-kicker", text: underground ? "ABOVE GROUND" : (area?.name ?? "").toUpperCase() }),
      el("span", { class: "sky-now" }, weatherIcon(condition, now?.day ?? true),
        el("span", { class: "sky-temp", text: temp }), el("span", { class: "sky-word", text: underground ? word.toUpperCase() : word })),
    ];
    if (hours) parts.push(hours); // replaceChildren would print a missing one as "null"
    chip.replaceChildren(...parts);
    chip.setAttribute("aria-label", `Weather ${underground ? "above ground" : `in ${area?.name ?? "the city"}`}: ${temp ? `${now.temp_f} degrees, ` : ""}${word}. Open the next hours.`);
    chip.dataset.condition = condition;
    chip.hidden = false;
  }

  // The panel with the next 12 hours, for the area the map is looking at.
  panelContent() {
    const here = this.here();
    const radar = this.radar;
    const nodes = [];
    if (here?.falling) {
      nodes.push(el("p", { class: "wx-now" }, `${intensityWord(here.falling.rate).replace(/^./, (c) => c.toUpperCase())} ${here.falling.kind} right here now (${here.falling.rate} mm per hour).`));
    }
    if (radar) {
      nodes.push(el("p", { class: `wx-radar${radar.stale ? " stale" : ""}`, text: radar.stale
        ? `Radar picture is ${oldText(radar.age_seconds)}: not live right now.`
        : `Radar ${agoText(radar.age_seconds)}: ${radar.cells.length ? `rain or snow in ${radar.cells.length} km² around the city.` : "dry around the city."}` }));
    }
    if (here?.area) {
      const list = el("ol", { class: "wx-hours" }, ...here.area.hours.map((hour) => el("li", { class: "wx-hour" },
        el("span", { class: "wx-hour-time", text: hourLabel(hour.start) }),
        weatherIcon(hour.condition, hour.day),
        el("span", { class: "wx-hour-temp", text: `${hour.temp_f}°F` }),
        el("span", { class: "wx-hour-text", text: hour.text }),
        el("span", { class: "wx-hour-rain", text: hour.rain_chance ? `${hour.rain_chance}%` : "" }))));
      nodes.push(list);
      if (here.area.stale) nodes.push(el("p", { class: "wx-radar stale", text: "This forecast hasn't been updated for a while." }));
    }
    nodes.push(el("div", { class: "wx-legend", "aria-label": "Rain on the map, from light to violent" },
      ...LEGEND.map(([word]) => el("span", { class: "wx-legend-item" }, el("i", { class: `wx-swatch wx-swatch-${word}` }), word))));
    nodes.push(el("p", { class: "panel-note", text: `${WEATHER_CREDIT} Times are New York time.` }));
    return { title: here?.area ? here.area.name.toUpperCase() : "WEATHER", nodes };
  }
}
