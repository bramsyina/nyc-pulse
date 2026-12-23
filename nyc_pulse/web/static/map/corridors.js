// The 50 priority bus corridors at street level, in two ways:
//
// - quiet: from far away you can't see single buses, so the corridors show as calm lines with
//   a slow flow in the direction the buses drive. Closer by they make room for the real buses.
// - the Corridors view: all 50, colored by how their official speed changed. Tap one for more.
//
// The words and numbers come ready-made from the server (corridor_data.py), so the map never
// says something else than the pages do. Colors are neutral on purpose: blue and orange, not
// green and red, because this shows a change and doesn't judge it.

import { BUSES_FROM_ZOOM } from "./buslayer.js";

export const CORRIDOR_LAYERS = { quiet: "st-corridor-quiet", flow: "st-corridor-flow", casing: "st-corridor-casing", line: "st-corridor-line", tap: "st-corridor-tap", number: "st-corridor-number" };
const VIEW = ["casing", "line", "tap", "number"];
const COLORS = { faster: "#1d63d8", slower: "#dd5f1f", "no clear change": "#6d6787" }; // no number: light grey
const NO_NUMBER = "#a5a2b5";
const CITY_BOUNDS = [[-74.19, 40.55], [-73.76, 40.89]];
const CREDIT = "Bus speeds: MTA (data.ny.gov). Bus corridors: NYC DOT and MTA. Not affiliated.";
const EMPTY = { type: "FeatureCollection", features: [] };

// --- the flow: a short dash that travels along the line ------------------------------------

export const FLOW_STEPS = 28;
const DASH = 5; // in line widths
const GAP = 23;

/** The dash pattern when the flow is at step 0, 1, ... FLOW_STEPS - 1. After that it repeats. */
export function flowDash(step) {
  const moved = ((step % FLOW_STEPS) / FLOW_STEPS) * (DASH + GAP);
  if (moved <= GAP) return [0, moved, DASH, GAP - moved];
  const wrapped = moved - GAP; // the dash runs over the end of the pattern: its head is back at the start
  return [wrapped, GAP, DASH - wrapped, 0];
}

/** The smallest box around lines: [[west, south], [east, north]]. */
export function boundsOf(lines) {
  const points = lines.flat();
  const lons = points.map(([lon]) => lon);
  const lats = points.map(([, lat]) => lat);
  return [[Math.min(...lons), Math.min(...lats)], [Math.max(...lons), Math.max(...lats)]];
}

/** Halfway the longest line: that's where the number goes. */
export function middleOf(lines) {
  const longest = lines.reduce((a, b) => (b.length > a.length ? b : a));
  return longest[Math.floor(longest.length / 2)];
}

/** How far a point is from a line, both in screen pixels. */
export function pixelsToLine({ x, y }, points) {
  let best = Infinity;
  for (let i = 1; i < points.length; i++) {
    const [a, b] = [points[i - 1], points[i]];
    const [dx, dy] = [b.x - a.x, b.y - a.y];
    const along = Math.max(0, Math.min(1, ((x - a.x) * dx + (y - a.y) * dy) / (dx * dx + dy * dy || 1)));
    best = Math.min(best, Math.hypot(x - a.x - along * dx, y - a.y - along * dy));
  }
  return best;
}

// --- the layer --------------------------------------------------------------------------------

export class Corridors {
  constructor(map, { getJSON, el, panel, before, top, onView }) {
    Object.assign(this, { map, getJSON, el, panel, onView });
    this.settings = { world: "underground", visible: true, graphics: "high", still: false };
    this.view = false;
    this.picked = null;
    this.lines = null; // id -> its lines
    this.info = new Map(); // id -> its words and numbers
    const source = { type: "geojson", data: EMPTY, attribution: CREDIT };
    map.addSource("corridors", source);
    map.addSource("corridor-numbers", { ...source });
    const layout = { visibility: "none", "line-join": "round" };
    // Both directions side by side, each on its own right-hand side, like the buses.
    const side = ["interpolate", ["linear"], ["zoom"], 10, 1, 13.5, 2.6];
    const closeBy = [BUSES_FROM_ZOOM - 0.3, BUSES_FROM_ZOOM + 0.5];
    const fade = (opacity) => ["interpolate", ["linear"], ["zoom"], closeBy[0], opacity, closeBy[1], 0];
    const add = (id, type, sourceName, extra, beforeId) => map.addLayer({ id: CORRIDOR_LAYERS[id], type, source: sourceName, ...extra }, beforeId);
    add("quiet", "line", "corridors", { maxzoom: closeBy[1], layout: { ...layout, "line-cap": "round" }, paint: {
      "line-color": "#7a6fe0", "line-width": ["interpolate", ["linear"], ["zoom"], 9.5, 1.3, 13.5, 3.2], "line-offset": side, "line-opacity": fade(0.5) } }, before);
    add("flow", "line", "corridors", { maxzoom: closeBy[1], layout, paint: {
      "line-color": "#4a3fd0", "line-width": ["interpolate", ["linear"], ["zoom"], 9.5, 1.5, 13.5, 3.6], "line-offset": side, "line-opacity": fade(0.9), "line-dasharray": flowDash(0) } }, before);
    const wide = (extra) => ["interpolate", ["linear"], ["zoom"], 9.5, 2.6 + extra, 13, 6 + extra, 16, 9 + extra];
    add("casing", "line", "corridors", { layout: { ...layout, "line-cap": "round" }, paint: { "line-color": "#ffffff", "line-width": wide(2.6), "line-opacity": 0.95 } }, top);
    add("line", "line", "corridors", { layout: { ...layout, "line-cap": "round" }, paint: { "line-color": ["get", "color"], "line-width": wide(0) } }, top);
    add("tap", "line", "corridors", { layout, paint: { "line-color": "#000000", "line-width": 24, "line-opacity": 0 } }, top); // easier to hit with a finger
    add("number", "symbol", "corridor-numbers", {
      layout: { visibility: "none", "text-field": ["to-string", ["get", "id"]], "text-font": ["Nunito ExtraBold"], "text-size": ["interpolate", ["linear"], ["zoom"], 9.5, 11, 13, 16], "text-padding": 1 },
      paint: { "text-color": ["get", "color"], "text-halo-color": "#ffffff", "text-halo-width": 2.4 },
    }, top);
  }

  get street() {
    return this.settings.world === "street";
  }

  get quiet() {
    return this.street && this.settings.visible && !this.view;
  }

  configure(settings) {
    Object.assign(this.settings, settings);
    if (!this.street) this.view = false; // buses are a thing of the street: no corridors underground
    const showView = this.street && this.view;
    const flowing = this.quiet && this.settings.graphics === "high" && !this.settings.still;
    for (const [name, id] of Object.entries(CORRIDOR_LAYERS)) {
      const on = VIEW.includes(name) ? showView : name === "flow" ? flowing : this.quiet;
      this.map.setLayoutProperty(id, "visibility", on ? "visible" : "none");
    }
    this.flowing = flowing;
    if (this.quiet || showView) this.load();
  }

  /** Called every frame: moves the flow a little, at a calm pace. */
  tick(time) {
    if (!this.flowing || !this.lines || this.map.getZoom() > BUSES_FROM_ZOOM + 0.5) return false;
    const step = Math.floor(time / 110) % FLOW_STEPS;
    if (step !== this.step) {
      this.step = step;
      this.map.setPaintProperty(CORRIDOR_LAYERS.flow, "line-dasharray", flowDash(step));
    }
    return true;
  }

  load() {
    this.loading ??= Promise.all([this.getJSON("/api/map/corridors"), this.refresh()]).then(([{ corridors }]) => {
      this.lines = new Map(corridors.map(({ id, lines }) => [id, lines]));
      this.draw();
    }).catch(() => {
      this.loading = null; // try again the next time something changes
    });
    return this.loading;
  }

  async refresh() {
    const { corridors, newest } = await this.getJSON("/api/map/corridor-speeds");
    this.newest = newest;
    this.info = new Map(corridors.map((c) => [c.id, c]));
  }

  color(id) {
    return COLORS[this.info.get(id)?.verdict] ?? NO_NUMBER;
  }

  draw() {
    const ids = [...this.lines.keys()];
    this.map.getSource("corridors").setData({ type: "FeatureCollection", features: ids.flatMap((id) => this.lines.get(id).map((coordinates) => (
      { type: "Feature", geometry: { type: "LineString", coordinates }, properties: { id, color: this.color(id) } }))) });
    this.map.getSource("corridor-numbers").setData({ type: "FeatureCollection", features: ids.map((id) => (
      { type: "Feature", geometry: { type: "Point", coordinates: middleOf(this.lines.get(id)) }, properties: { id, color: this.color(id) } })) });
  }

  // --- the view ------------------------------------------------------------------------------------

  show(on) {
    this.view = on;
    this.pick(null);
    this.onView(on);
  }

  pick(id) {
    this.picked = id;
    const strong = id === null ? 1 : ["case", ["==", ["get", "id"], id], 1, 0.25];
    for (const name of ["casing", "line"]) this.map.setPaintProperty(CORRIDOR_LAYERS[name], "line-opacity", strong);
    this.map.setPaintProperty(CORRIDOR_LAYERS.number, "text-opacity", strong);
  }

  /** Which corridor was tapped? The closest one: from far away they lie close together. */
  at(point) {
    const box = [[point.x - 10, point.y - 10], [point.x + 10, point.y + 10]];
    const layers = [this.view ? CORRIDOR_LAYERS.tap : CORRIDOR_LAYERS.quiet].filter((id) => this.map.getLayoutProperty(id, "visibility") === "visible");
    if (!layers.length) return null;
    const ids = [...new Set(this.map.queryRenderedFeatures(box, { layers }).map((feature) => feature.properties.id))];
    const away = (id) => Math.min(...this.lines.get(id).map((line) => pixelsToLine(point, line.map((spot) => this.map.project(spot)))));
    return ids.map((id) => [away(id), id]).sort((a, b) => a[0] - b[0])[0]?.[1] ?? null;
  }

  /** covered: how much of a phone's screen the panel takes, from the bottom, in pixels. */
  move(bounds, pitch, covered = innerHeight * 0.45) {
    const wide = innerWidth > 640;
    // Leave room for the panel: on the right on a wide screen, at the bottom on a phone.
    // On a small phone, always keep a strip of 120 pixels, or the map couldn't fit anything.
    const padding = wide ? { top: 90, bottom: 60, left: 50, right: Math.min(440, innerWidth * 0.4) }
      : { top: 75, bottom: Math.min(covered + 12, innerHeight - 75 - 120), left: 24, right: 24 };
    this.map.fitBounds(bounds, { padding, pitch, bearing: 0, maxZoom: 14.2, duration: this.panel.still() ? 0 : 1400 });
  }

  /** The whole city with all 50. */
  async openAll() {
    const { el } = this;
    this.show(true);
    this.move(CITY_BOUNDS, 20);
    const body = el("div", { class: "corridor-body" }, el("p", { class: "muted", text: "Loading…" }));
    this.panel.open("corridors", "BUS CORRIDORS", "50 streets, before and now", body);
    await this.load();
    if (!this.info.size) return body.replaceChildren(el("p", { class: "muted", text: "Couldn't load the corridors. Close this and try again." }));
    const count = (words) => [...this.info.values()].filter((c) => words.includes(c.verdict)).length;
    const row = (state, words, text) => el("li", {}, el("i", { class: `corridor-key ${state}` }), el("strong", { text: String(count(words)) }), el("span", { text }));
    body.replaceChildren(
      el("p", { text: "In July 2026 the city and the MTA picked 50 streets where buses should get 20% faster. The plan names no starting speed and no deadline." }),
      el("ul", { class: "corridor-legend" },
        row("faster", ["faster"], "faster"), row("slower", ["slower"], "slower"), row("same", ["no clear change"], "no clear change"),
        row("none", ["too early to tell", "no official speed data"], "too early to tell, or no data")),
      el("p", { class: "ev-small", text: `Official speeds, August to November 2026 next to the same months in 2025 (our own choice), weekdays 7 AM to 7 PM. Newest data: ${this.newest}. This doesn't show what caused a change.` }),
      el("p", { class: "corridor-links" }, el("span", { text: "Tap a line for its numbers." }),
        el("a", { class: "panel-link", href: "/corridors", text: "ALL 50 AS A LIST →" }),
        el("a", { class: "panel-link", href: "/corridors/method", text: "HOW WE MEASURE →" })));
  }

  /** One corridor. fly: also move the camera there (from a link, not from a tap). */
  async open(id, { fly = false } = {}) {
    const { el } = this;
    this.show(true);
    await this.load();
    const lines = this.lines?.get(id);
    if (!lines) return this.openAll();
    const body = el("div", { class: "corridor-body" });
    const fill = () => body.replaceChildren(...this.panelNodes(this.info.get(id)));
    this.panel.open("corridors", `BUS CORRIDOR ${id}`, this.info.get(id).name, body, () => this.refresh().then(fill, () => {}), 60_000);
    this.pick(id); // after opening: that closed the previous panel and its pick
    fill();
    // After filling: now we know how tall the panel is. On a phone, look straight down: a tilted
    // map slides the line behind the panel (checked for all 50).
    if (fly) this.move(boundsOf(lines), innerWidth > 640 ? 45 : 0, this.panel.covered());
  }

  panelNodes(c) {
    const { el } = this;
    const small = (text) => el("p", { class: "ev-small", text });
    const fact = (name, value) => el("div", {}, el("dt", { text: name }), el("dd", { text: value }));
    const mph = (value) => `${value.toFixed(1)} mph`;
    return [
      small(`${c.boroughs} · ${c.from_to} (${c.ends})`),
      ...(c.change === null ? [el("p", { class: "corridor-verdict", text: c.verdict }), small(c.why)] : [
        el("p", { class: "corridor-verdict" }, el("strong", { text: c.change }), el("span", { text: ` ${c.verdict}` })),
        el("dl", { class: "corridor-facts" },
          fact("Aug-Nov 2025", mph(c.before)), fact("Aug-Nov 2026", mph(c.now)),
          fact(`Other streets in ${c.place_in}`, c.context), fact("Bus trips behind this", c.trips.toLocaleString("en-US"))),
        small("Official speeds, weekdays 7 AM to 7 PM. This doesn't show what caused a change."),
      ]),
      el("h3", { class: "ev-day", text: "Speed now, our own measurement" }),
      c.own ? el("p", {}, el("strong", { text: `${c.own.mph.toFixed(1)} mph` }), el("span", { text: ` since ${c.own.since}` })) : small("Not enough live buses here right now."),
      small(`Status: ${c.status}${c.finished ? `. ${c.finished}` : ""}.`),
      el("a", { class: "panel-link", href: `/corridors/${c.id}`, text: "CHART AND DETAILS →" }),
    ];
  }
}
