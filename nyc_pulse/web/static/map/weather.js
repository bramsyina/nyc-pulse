// Weather on the map: shadows, rain and snow at street level (skylayer.js, sky.js), and a
// weather chip in both worlds (underground it's a small "above ground" sign).
//
// /api/weather/now every 2 minutes: the radar's wet cells (NOAA MRMS, about
// 1 km) and each area's next hours (National Weather Service).
//
// The shadows on the city come from the forecast for the area in the middle of the
// map; rain and snow fall only over the radar's wet cells, more and faster the harder
// it falls. Looks: ?look=shadows|wisps|mist.

import { demoWeather } from "./sky.js";
import { SKY_LOOKS, SkyLayer } from "./skylayer.js";
import { agoText, intensityWord, nearestArea, oldText, rainHere } from "./fields.js";
import { conditionWord, weatherIcon } from "./icons.js";

export const WEATHER_CREDIT = "Radar: NOAA MRMS · Forecast: National Weather Service. Not affiliated.";
// The panel's key: how the city looks in the rain, from light to violent (a bit darker, more rain).
export const LEGEND = ["light", "moderate", "heavy", "violent"];

const nyHour = new Intl.DateTimeFormat("en-US", { timeZone: "America/New_York", hour: "numeric" });
export const hourLabel = (seconds) => nyHour.format(new Date(seconds * 1000)).replace(" ", "\u202f");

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
  constructor(map, { getJSON, before, chip, onUpdate, demo = null }) {
    this.demo = demo ? demoWeather(demo) : null; // dev only: pretend weather (?dev&sky=rain)
    this.map = map;
    this.getJSON = getJSON;
    this.chip = chip;
    this.onUpdate = onUpdate;
    this.data = null;
    this.timer = null;
    this.settings = { world: "underground", style: SKY_LOOKS[0], graphics: "high", still: false, visible: true };
    this.sky = new SkyLayer();
    map.addLayer(this.sky, before); // under the station dots and labels you tap
  }

  configure({ world, style, graphics, still, visible }) {
    Object.assign(this.settings, Object.fromEntries(Object.entries({ world, style, graphics, still, visible })
      .filter(([, v]) => v !== undefined && v !== null)));
    const { visible: on } = this.settings;
    this.sky.configure({
      visible: this.settings.world === "street" && on, look: this.settings.style,
      graphics: this.settings.graphics, still: this.settings.still,
    });
    this.draw();
    this.updateChip();
    if (on && !this.wasOn && this.timer) this.refresh(); // switched back on: get fresh weather
    this.wasOn = on;
  }

  async refresh() {
    clearTimeout(this.timer);
    if (document.hidden) return;
    this.timer = setTimeout(() => this.refresh(), 120_000);
    if (!this.settings.visible) return; // switched off in the layers menu: don't ask for it
    try {
      this.data = await this.getJSON("/api/weather/now");
      this.loadedAt = Date.now();
      this.draw();
    } catch {
      /* keep the last weather; try again later */
    }
    this.updateChip();
  }

  pause() {
    clearTimeout(this.timer);
  }

  get radar() {
    return this.data?.radar ?? null;
  }

  /** The radar's wet cells right now, or none when the picture is too old to call live
      (or the weather is switched off, and so no longer refreshed). */
  get liveCells() {
    if (!this.settings.visible) return [];
    if (this.demo) return this.demo.radar.cells;
    const radar = this.radar;
    if (!radar || radar.stale || Date.now() - this.loadedAt > 10 * 60_000) return [];
    return radar.cells;
  }

  /** Does the map need to keep repainting (drifting shadows, falling rain)? */
  get animating() {
    return this.sky.busy;
  }

  // Hand the sky the weather for where the map is looking.
  draw() {
    let radar = this.radar;
    let hour = this.here()?.now ?? null;
    if (this.demo) ({ radar, hour } = this.demo);
    this.sky.setWeather(hour, radar);
    const cells = radar?.cells ?? [];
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
    if (!this.settings.visible || !here || (!here.now && !here.falling)) {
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
      word = `${intensityWord(falling.rate, falling.kind)} ${what} now`.replace(/^./, (c) => c.toUpperCase());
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
      nodes.push(el("p", { class: "wx-now" }, `${intensityWord(here.falling.rate, here.falling.kind).replace(/^./, (c) => c.toUpperCase())} ${here.falling.kind} right here now (${here.falling.rate} mm per hour).`));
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
      ...LEGEND.map((word) => el("span", { class: "wx-legend-item" }, el("i", { class: `wx-swatch wx-swatch-${word}` }), word))));
    nodes.push(el("p", { class: "panel-note", text: `${WEATHER_CREDIT} Times are New York time.` }));
    return { title: here?.area ? here.area.name.toUpperCase() : "WEATHER", nodes };
  }
}
