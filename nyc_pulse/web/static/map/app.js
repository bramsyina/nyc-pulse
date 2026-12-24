// NYC Pulse: the live map in two worlds.
//
// One MapLibre map holds both worlds: the underground style's layers (ids
// "ug-...") and the street style's ("st-..."). Only one world is visible at a
// time; switching flips which layers show, behind a short "descend / rise"
// transition. Mini trains are drawn by our own WebGL layer (trains.js).
//
// Data: /api/map/lines and /api/map/stations once, /api/map/trains every
// ~20 s, /api/lines (line health) every minute. At street level also Citi
// Bike (bikes.js), buses (buses.js) and the weather (weather.js). Everything
// pauses while the tab is hidden.

import {
  AttributionControl,
  Map as MapLibreMap,
  Marker,
  NavigationControl,
} from "/static/vendor/maplibre-gl-6.23.0/maplibre-gl.mjs";
import { AREA_LAYER, BIKE_CREDIT, Bikes, CLICKABLE_LAYERS, STATE_WORDS } from "./bikes.js";
import { Buses, STOP_LAYER, STOPS_FROM_ZOOM } from "./buses.js";
import { City } from "./city.js";
import { CORRIDOR_LAYERS, Corridors } from "./corridors.js";
import { bigEventEnding, bikesNear, closestStop, endingText, heavyWeatherAt, troubledLines } from "./connections.js";
import { bikeRow, EVENT_LAYERS, Events } from "./events.js";
import { agoText, kmBetween, oldText } from "./fields.js";
import { fitInstalledScreen, isInstalled, registerServiceWorker, setupInstallHint } from "./install.js";
import { LAYERS_KEY, readLayers, writeLayers } from "./layers.js";
import { landingCenter } from "./landing.js";
import { Track, TrainsLayer } from "./trains.js";
import { Water } from "./water.js";
import { Weather } from "./weather.js";

// --- settings -----------------------------------------------------------------

const params = new URLSearchParams(location.search);
const reducedMotion = matchMedia("(prefers-reduced-motion: reduce)");
const coarsePointer = matchMedia("(pointer: coarse)").matches;

// Taste tests: ?look=ghost,pastel,spark,pins,radar (any order) or the panel shown with ?dev.
const LOOK_CHOICES = {
  buildings: ["dotted", "ghost", "bare"],
  palette: ["pastel", "vivid"],
  city: ["era", "soft", "white"], // our own buildings: by era and type / soft pastel / mostly white
  water: ["aqua", "glass", "lagoon"], // glossy aqua / deep blue glass / bright lagoon
  trains: ["capsule", "spark"],
  bikes: ["bubbles", "pins", "glow"],
  buses: ["toy", "paper", "streak"], // glossy toy bus / paper cut-out / streak of light (buslayer.js)
  weather: ["shadows", "wisps", "mist"], // the sky (skylayer.js)
  events: ["balloons", "tickets", "beams"], // event markers at street level (eventart.js)
};
const look = { buildings: "dotted", palette: "vivid", city: "era", water: "aqua", trains: "capsule", bikes: "bubbles", buses: "toy", weather: "shadows", events: "balloons" };
for (const token of (params.get("look") || "").toLowerCase().split(",")) {
  for (const [kind, choices] of Object.entries(LOOK_CHOICES)) {
    if (choices.includes(token)) look[kind] = token;
  }
}
const showTastePanel = params.has("look") || params.has("dev");
// Dev only: ?dev&flag=G,L pretends those lines are in trouble, to check the warning look.
const demoFlags = showTastePanel ? (params.get("flag") || "").toUpperCase().split(",").filter(Boolean) : [];

function defaultGraphics() {
  const smallScreen = Math.min(screen.width, screen.height) < 700;
  const lowMemory = navigator.deviceMemory !== undefined && navigator.deviceMemory < 4;
  return (coarsePointer && smallScreen) || lowMemory ? "low" : "high";
}

function stored(key, allowed, fallback) {
  try {
    const value = localStorage.getItem(key);
    return allowed.includes(value) ? value : fallback;
  } catch {
    return fallback; // storage can be blocked; the defaults are fine
  }
}

function storedText(key) {
  try {
    return localStorage.getItem(key);
  } catch {
    return null;
  }
}

function store(key, value) {
  try {
    localStorage.setItem(key, value);
  } catch {
    /* not important */
  }
}

let graphics = stored("nycpulse.graphics", ["low", "high"], defaultGraphics());
let world = stored("nycpulse.world", ["underground", "street"], "underground");
// Links from the corridor pages: /?corridor=39 or /?corridors=all. They're about the street, so start there.
const corridorLink = params.has("corridors") ? "all" : Number.parseInt(params.get("corridor"), 10) || null;
if (corridorLink) world = "street";
const shown = readLayers(storedText(LAYERS_KEY)); // the layers menu: {trains: true, bikes: true, ...}

// --- the look of each world ------------------------------------------------------

const SKY = {
  underground: {
    "sky-color": "#050608",
    "horizon-color": "#0c0b09",
    "fog-color": "#050608",
    "sky-horizon-blend": 0.5,
    "horizon-fog-blend": 0.9,
    "fog-ground-blend": 0.75,
    "atmosphere-blend": 0,
  },
  pastel: {
    "sky-color": "#5fb4f2",
    "horizon-color": "#f2fbff",
    "fog-color": "#e9f6fb",
    "sky-horizon-blend": 0.7,
    "horizon-fog-blend": 0.6,
    "fog-ground-blend": 0.65,
    "atmosphere-blend": 0,
  },
  vivid: {
    "sky-color": "#1576e6",
    "horizon-color": "#e9f8ff",
    "fog-color": "#dff4fb",
    "sky-horizon-blend": 0.75,
    "horizon-fog-blend": 0.55,
    "fog-ground-blend": 0.65,
    "atmosphere-blend": 0,
  },
};

const LIGHT = {
  underground: { anchor: "viewport", color: "#93a6e8", intensity: 0.5, position: [1.3, 120, 35] },
  street: { anchor: "viewport", color: "#ffffff", intensity: 0.42, position: [1.35, 200, 38] },
};

const PALETTES = {
  pastel: {
    "st-ground": { "background-color": "#eef4ef" },
    "st-landuse": { "fill-color": "#e6eeea" },
    "st-grass": { "fill-color": ["match", ["get", "class"], "wood", "#86cf74", "#b8e3a2"] }, // woods deeper than lawns
    "st-park": { "fill-color": "#a9dc90" },
    "st-water": { "fill-color": "#8fd9e6" },
    "st-buildings": {
      "fill-extrusion-color": ["interpolate", ["linear"], ["coalesce", ["get", "render_height"], 10],
        0, "#f8fbfa", 30, "#eef6f5", 90, "#d9f0f0", 200, "#b9e6ec", 400, "#9fdbe6"],
    },
  },
  vivid: {
    "st-ground": { "background-color": "#eaf5e8" },
    "st-landuse": { "fill-color": "#e4f0e6" },
    "st-grass": { "fill-color": ["match", ["get", "class"], "wood", "#2fa24a", "#79d25a"] },
    "st-park": { "fill-color": "#55c443" },
    "st-water": { "fill-color": "#1fc2dc" },
    "st-buildings": {
      "fill-extrusion-color": ["interpolate", ["linear"], ["coalesce", ["get", "render_height"], 10],
        0, "#ffffff", 30, "#f4fbfb", 90, "#d2f2f5", 200, "#8fdeea", 400, "#57cde2"],
    },
  },
};

const WORLD_PREFIX = { underground: "ug-", street: "st-" };

// Rising to street level lands you at least this close: in between the real
// buildings and trees. From there you can zoom out to the whole city in 3D.
const STREET_LANDING_ZOOM = 15.2;

function homeView(forWorld) {
  const portrait = innerHeight > innerWidth;
  const low = graphics === "low";
  const street = forWorld === "street";
  // Bigger windows show more city at the same zoom, so zoom in a little on them.
  const wide = Math.max(0, Math.min(0.5, Math.log2(innerWidth / 1280) * 0.7));
  return {
    center: street ? (portrait ? [-73.992, 40.735] : [-73.99, 40.728]) : portrait ? [-73.988, 40.734] : [-73.958, 40.712],
    zoom: street ? STREET_LANDING_ZOOM : portrait ? 11.9 : 12.4 + wide,
    pitch: low ? (street ? 52 : 42) : street ? 70 : 55,
    bearing: 29, // Manhattan's street grid runs 29 degrees east of north: this makes it point "up"
  };
}

// --- small helpers ---------------------------------------------------------------

const $ = (selector) => document.querySelector(selector);

async function getJSON(url) {
  const response = await fetch(url, { headers: { Accept: "application/json" } });
  if (!response.ok) throw Object.assign(new Error(`${url}: ${response.status}`), { status: response.status });
  return response.json();
}

function element(tag, attributes = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attributes)) {
    if (key === "class") node.className = value;
    else if (key === "text") node.textContent = value;
    else node.setAttribute(key, value);
  }
  for (const child of children) if (child) node.append(child);
  return node;
}

function badge(lineId, label) {
  return element("span", { class: `badge line-${lineId}`, text: label ?? lineId });
}

const nyClock = new Intl.DateTimeFormat("en-US", { timeZone: "America/New_York", hour: "numeric", minute: "2-digit" });

function tickClock() {
  $("#clock").textContent = nyClock.format(new Date());
}

// --- the map ---------------------------------------------------------------------

async function loadStyle() {
  const [underground, street] = await Promise.all([
    getJSON("/static/map/styles/underground.json"),
    getJSON("/static/map/styles/street.json"),
  ]);
  return {
    version: 8,
    glyphs: underground.glyphs,
    sources: { ...street.sources, ...underground.sources },
    layers: [...street.layers, ...underground.layers],
    sky: SKY.underground,
    light: LIGHT.underground,
  };
}

const style = await loadStyle();
const baseOpacity = {}; // the styles' own line opacities, for dimming and highlighting
for (const layer of style.layers) {
  if (layer.type === "line") baseOpacity[layer.id] = layer.paint["line-opacity"] ?? 1;
}

const map = new MapLibreMap({
  container: "map",
  style,
  // A link to the corridors starts far out: no need to load the street first and then fly away from it.
  ...(corridorLink ? { center: [-73.97, 40.73], zoom: 9.9, pitch: 20, bearing: 0 } : homeView(world)),
  maxBounds: [[-74.65, 40.15], [-73.3, 41.15]], // extra sea in the south: on a phone a panel covers the lower half
  minZoom: 9.5,
  maxZoom: 17.5,
  maxPitch: graphics === "low" ? 55 : 72,
  attributionControl: false,
  pixelRatio: Math.min(devicePixelRatio, graphics === "low" ? 1.5 : 2),
  canvasContextAttributes: { antialias: graphics === "high" },
  fadeDuration: 180,
});
map.addControl(new AttributionControl({ compact: true }), "bottom-right");
if (params.has("dev")) window.nycMap = map; // for poking around in the browser console
if (!coarsePointer) map.addControl(new NavigationControl({ visualizePitch: true }), "bottom-right");

let trains = null; // the TrainsLayer, once the track has loaded
let bikes = null; // Citi Bike stations (street level)
let buses = null; // live buses and their stops (street level)
let corridors = null; // the 50 priority bus corridors (street level)
let weather = null; // shadows, rain, snow and the weather chip
let openListWhenReady = false;
let events = null; // what's on: markers, signs and the Tonight list
let stationPoints = []; // every subway station, for "nearest station"
let city = null; // our own buildings and trees (street level)
let water = null; // the glossy water's shallows and shimmer
const dataNotes = { bikes: null, buses: null, radar: null }; // how old each kind of data is
let statuses = {}; // line id -> its entry from /api/lines
let flagged = []; // line ids with a problem right now
let highlighted = null; // line ids picked by a click

// --- worlds, looks and graphics ----------------------------------------------------

function setVisible(id, visible) {
  if (map.getLayer(id)) map.setLayoutProperty(id, "visibility", visible ? "visible" : "none");
}

function applyWorld() {
  for (const layer of map.getStyle().layers) {
    if (layer.id.startsWith("ug-") || layer.id.startsWith("st-")) {
      setVisible(layer.id, layer.id.startsWith(WORLD_PREFIX[world]));
    }
  }
  const underground = world === "underground";
  const high = graphics === "high";
  // Building variants and graphics levels.
  setVisible("ug-buildings-dotted", underground && shown.buildings && (look.buildings === "dotted" || (look.buildings === "ghost" && !high)));
  setVisible("ug-buildings-ghost", underground && shown.buildings && look.buildings === "ghost" && high);
  setVisible("st-buildings", !underground && shown.buildings && !city?.ready); // OpenFreeMap's, until ours are there
  setVisible("ug-line-glow", underground && high);

  for (const [layer, paint] of Object.entries(PALETTES[look.palette])) {
    for (const [property, value] of Object.entries(paint)) map.setPaintProperty(layer, property, value);
  }
  map.setSky(underground ? SKY.underground : SKY[look.palette]);
  map.setLight(LIGHT[world]);
  corridors?.configure({ world, graphics, visible: shown.buses, still: reducedMotion.matches });
  const overview = Boolean(corridors?.view); // the Corridors view is about 50 lines: trains, bikes and weather step aside
  city?.configure({ world, look: look.city, graphics, buildings: shown.buildings, trees: shown.trees });
  water?.configure({ world, look: look.water, graphics, still: reducedMotion.matches });
  trains?.configure({ world, style: look.trains, trails: high, visible: shown.trains && !overview });
  bikes?.configure({ world, style: look.bikes, graphics, visible: shown.bikes && !overview });
  buses?.configure({ world, style: look.buses, graphics, visible: shown.buses });
  weather?.configure({ world, style: look.weather, graphics, still: reducedMotion.matches, visible: shown.weather && !overview });
  events?.configure({ world, style: look.events, visible: shown.events });
  showHubs();
  renderDataNote();

  document.body.dataset.world = world;
  $("#corridors-button").setAttribute("aria-pressed", String(overview));
  $("#corridors-exit").hidden = !overview;
  document.body.dataset.gfx = graphics;
  document.body.dataset.palette = look.palette;
  const button = $("#world-switch");
  button.setAttribute("aria-pressed", String(!underground));
  button.querySelector(".btn-world-label").textContent = underground ? "RISE TO STREET LEVEL" : "DESCEND UNDERGROUND";
  document.querySelector('meta[name="theme-color"]').content = underground ? "#050608" : "#2a8ff0";
  applyLineEmphasis();
}

function applyGraphics() {
  map.setPixelRatio(Math.min(devicePixelRatio, graphics === "low" ? 1.5 : 2));
  map.setMaxPitch(graphics === "low" ? 55 : 72);
  for (const button of document.querySelectorAll("[data-gfx]")) {
    if (button.tagName === "BUTTON") button.setAttribute("aria-checked", String(button.dataset.gfx === graphics));
  }
  applyWorld();
}

// A filter matching track used by any of the given lines (see "ids" in map_api.py).
function usedBy(lineIds) {
  return lineIds.length ? ["any", ...lineIds.map((id) => ["in", ` ${id} `, ["get", "ids"]])] : ["boolean", false];
}

function applyLineEmphasis() {
  // While a line is picked, only its own warning stays lit.
  const warn = highlighted ? flagged.filter((id) => highlighted.includes(id)) : flagged;
  for (const id of ["ug-line-warning", "st-line-warning"]) {
    if (map.getLayer(id)) map.setFilter(id, usedBy(warn));
  }
  // The thin core under the LED beads turns warning red; the beads keep the line's color.
  map.setPaintProperty("ug-line-core", "line-color", ["case", usedBy(warn), "#ff3b1f", ["get", "color"]]);
  for (const [id, base] of Object.entries(baseOpacity)) {
    if (!/^(ug|st)-line/.test(id) || id.includes("warning")) continue;
    const calm = corridors?.view ? base * 0.3 : base; // an orange subway line shouldn't look like a slower corridor
    const value = highlighted ? ["case", usedBy(highlighted), base, base * 0.12] : calm;
    map.setPaintProperty(id, "line-opacity", value);
  }
  trains?.configure({ highlight: highlighted });
}

// --- the descend / rise transition --------------------------------------------------

const veil = $("#veil");
let switching = false;

function animate(target, keyframes, duration, easing = "ease-in-out") {
  return target.animate(keyframes, { duration, easing, fill: "forwards" }).finished;
}

async function switchWorld() {
  if (switching) return;
  switching = true;
  closePanel();
  const next = world === "underground" ? "street" : "underground";
  const down = next === "underground";
  const here = { center: map.getCenter().toArray(), zoom: map.getZoom() };
  const landing = down ? here.center : landingCenter(here, homeView("underground"), homeView("street"));
  veil.dataset.mode = down ? "descend" : "rise";
  const sky = veil.querySelector(".veil-sky");
  const dots = veil.querySelector(".veil-dots");

  if (reducedMotion.matches) {
    // A plain crossfade, no camera movement.
    await animate(veil, [{ opacity: 0 }, { opacity: 1 }], 260);
    world = next;
    applyWorld();
    map.jumpTo({ center: landing, pitch: homeView(world).pitch, zoom: down ? map.getZoom() : Math.max(map.getZoom(), STREET_LANDING_ZOOM) });
    await animate(veil, [{ opacity: 1 }, { opacity: 0 }], 420);
  } else {
    const start = { zoom: map.getZoom(), pitch: map.getPitch() };
    const settleZoom = down ? start.zoom : Math.max(start.zoom, STREET_LANDING_ZOOM);
    // 1. The camera dips (down) or lifts (up) while the curtain closes.
    map.easeTo({
      zoom: start.zoom + (down ? 0.6 : -0.45),
      pitch: down ? Math.min(map.getMaxPitch(), start.pitch + 14) : Math.max(15, start.pitch - 22),
      duration: 850,
      easing: (t) => t * t * t,
    });
    veil.animate([{ opacity: 0 }, { opacity: 1 }], { duration: 300, fill: "forwards" });
    await Promise.all([
      animate(sky, [{ transform: "translateY(-100%)" }, { transform: "translateY(0)" }], 850, "cubic-bezier(.5,0,.75,0)"),
      animate(dots, [{ opacity: 0 }, { opacity: down ? 0.9 : 0.25 }], 850),
    ]);
    // 2. Behind the curtain: the other world. Rising from far out, the camera also skips
    // most of the way in: flying through every zoom would download tiles nobody sees.
    if (!down) map.jumpTo({ center: landing, zoom: Math.max(map.getZoom(), settleZoom - 0.6) });
    world = next;
    applyWorld();
    // 3. The camera settles and the curtain opens; underground, the dots dissolve last.
    map.easeTo({ zoom: settleZoom, pitch: homeView(world).pitch, duration: 1100, easing: (t) => 1 - Math.pow(1 - t, 3) });
    await Promise.all([
      animate(sky, [{ transform: "translateY(0)" }, { transform: down ? "translateY(100%)" : "translateY(-100%)" }], 900, "cubic-bezier(.25,0,.5,1)"),
      animate(dots, [{ opacity: down ? 0.9 : 0.25 }, { opacity: 0 }], down ? 1300 : 500),
    ]);
    await animate(veil, [{ opacity: 1 }, { opacity: 0 }], 150);
  }
  store("nycpulse.world", world);
  switching = false;
}

// --- panels ----------------------------------------------------------------------

const infoPanel = $("#info-panel");
const skyChip = $("#sky-chip");
let panelTimer = null;

function closePanel() {
  for (const panel of [$("#about-panel"), $("#settings-panel")]) panel.hidden = true;
  document.querySelectorAll("[aria-controls]").forEach((b) => b.setAttribute("aria-expanded", "false"));
  infoPanel.hidden = true;
  infoPanel.replaceChildren();
  delete infoPanel.dataset.kind;
  skyChip?.setAttribute("aria-expanded", "false");
  clearInterval(panelTimer);
  buses?.closed();
  if (corridors?.picked) corridors.pick(null);
  if (highlighted) {
    highlighted = null;
    applyLineEmphasis();
  }
}

function panelHead(kicker, title, ...extra) {
  const close = element("button", { class: "panel-close", type: "button", "aria-label": "Close", text: "×" });
  close.addEventListener("click", closePanel);
  return element("header", { class: "panel-head" },
    element("div", {}, element("p", { class: "panel-kicker", text: kicker }), element("h2", { class: "panel-title", text: title }), ...extra),
    close);
}

// --- connections: bikes, weather and events around a problem (rules: connections.js) ---

function problemText(id) {
  const summary = lineSummary(statuses[id]);
  const real = summary.flag || statuses[id]?.trains_running === 0;
  return real ? summary.text : "Demo warning"; // only reachable with ?dev&flag=
}

// The line's problem and heavy weather next to each other. Two facts, no claim about a cause.
function factsNode(troubled, heavy) {
  const facts = troubled.map((id) => element("div", { class: "fact" }, badge(id, statuses[id]?.label), element("span", { text: problemText(id) })));
  if (!heavy) return element("div", { class: "facts" }, ...facts);
  facts.push(element("div", { class: "fact fact-weather" }, element("span", { class: "fact-kicker", text: "Weather" }),
    element("span", { text: `${heavy.text} now near ${heavy.stop.properties.name}` })));
  return element("div", {}, element("div", { class: "facts" }, ...facts),
    element("p", { class: "ev-small", text: "Two separate facts: we can't tell if they're connected." }));
}

async function fillBikes(holder, point) {
  try {
    const { stations, stale } = await bikes.current();
    const found = bikesNear(point, stations);
    const rows = found.map((one) => bikeRow(element, one));
    if (!rows.length) rows.push(element("p", { class: "ev-small", text: "No Citi Bike station with bikes within walking distance." }));
    if (stale) rows.unshift(element("p", { class: "ev-small stale", text: "The bike numbers aren't live right now." }));
    else if (found.length) rows.push(element("p", { class: "ev-small", text: "Walking times are estimates." }));
    holder.replaceChildren(...rows);
  } catch {
    holder.replaceChildren(element("p", { class: "ev-small", text: "Bike numbers aren't available right now." }));
  }
}

// What the other layers can add to a station's or a line's panel. The bike list keeps its
// old rows while new ones load, so the panel doesn't jump every half minute.
function connectionsBlock() {
  const ending = element("div");
  const facts = element("div");
  const title = element("h3", { class: "ev-day" });
  const list = element("div", { class: "ev-bikes" });
  const bikesPart = element("div", { hidden: "" }, title, list);
  const busesPart = element("div");
  return {
    node: element("div", {}, ending, facts, bikesPart, busesPart),
    // stops: where to look for heavy weather; near: the subway station the bikes are close to.
    update({ troubled, stops, near, bikeTitle, alwaysSayProblem = false, event = null }) {
      ending.replaceChildren(...(event ? [element("p", { class: "ev-note" }, element("strong", { text: endingText(event) }), ` · ${event.title}`)] : []));
      const heavy = troubled.length ? heavyWeatherAt(stops, weather?.liveCells ?? []) : null;
      facts.replaceChildren(...(troubled.length && (heavy || alwaysSayProblem) ? [factsNode(troubled, heavy)] : []));
      bikesPart.hidden = !troubled.length || !near || !bikes;
      if (!bikesPart.hidden) {
        title.textContent = bikeTitle;
        fillBikes(list, near.geometry.coordinates);
      }
      if (troubled.length && near && buses) buses.fillNearby(busesPart, near.geometry.coordinates, bikeTitle.replace("Bikes", "Buses"));
      else busesPart.replaceChildren();
    },
  };
}

async function openStation(stationId, name) {
  closePanel();
  const stop = stationPoints.find((station) => station.properties.id === stationId);
  const connections = connectionsBlock();
  const troubledHere = () => troubledLines(stop?.properties.lines ?? [], statuses, flagged);
  const rows = element("ol", { class: "led-rows" }, element("li", { class: "led-row muted", text: "LOADING…" }));
  const screen = element("div", { class: "led-screen" }, rows);
  const link = element("a", { class: "panel-link", href: `/board?station=${encodeURIComponent(stationId)}`, text: "FULL BOARD →" });
  infoPanel.replaceChildren(panelHead("STATION", name.toUpperCase()), screen, connections.node, link);
  infoPanel.hidden = false;

  async function load() {
    try {
      const data = await getJSON(`/api/stations/${encodeURIComponent(stationId)}/arrivals`);
      // With a problem, fewer trains: then the bikes and notes below stay in view.
      const items = data.arrivals.slice(0, troubledHere().length ? 4 : 8).map((arrival) =>
        element("li", { class: `led-row${arrival.delayed ? " delayed" : ""}` },
          badge(arrival.line, arrival.label),
          element("span", { class: "led-dest", text: (arrival.headsign || "").toUpperCase() }),
          element("span", { class: "led-when", text: arrival.minutes <= 0 ? "NOW" : `${arrival.minutes} MIN` })));
      rows.replaceChildren(...(items.length ? items : [element("li", { class: "led-row muted", text: "NO TRAINS EXPECTED SOON" })]));
    } catch (error) {
      rows.replaceChildren(element("li", { class: "led-row muted", text: error.status === 404 ? "NO DATA FOR THIS STATION" : "COULDN'T LOAD. TRYING AGAIN…" }));
    }
  }

  function connect() {
    if (!stop) return;
    const at = stop.geometry.coordinates;
    const listed = shown.events && events?.data && !events.data.stale ? events.data.events : [];
    connections.update({
      troubled: troubledHere(), stops: [stop], near: stop,
      bikeTitle: "Bikes nearby", alwaysSayProblem: true, event: bigEventEnding(at, listed, Date.now() / 1000),
    });
  }
  // The timer first: closing the panel while it's still loading has to stop it too.
  panelTimer = setInterval(() => { load(); connect(); }, 30_000);
  connect();
  await load();
}

function lineSummary(status) {
  if (!status || !status.has_data) return { text: "No live data right now", flag: false };
  const wait = (status.waits || []).find((w) => w.too_long);
  if (wait) {
    const minutes = Math.round(wait.seconds_since_last_train / 60);
    return { text: `No trains for ${minutes} min${wait.toward ? ` toward ${wait.toward}` : ""}`, flag: true };
  }
  const gap = status.gap || {};
  const every = gap.recent_median_seconds ? `every ${Math.round(gap.recent_median_seconds / 60)} min` : null;
  const normal = gap.normal_seconds ? `normal ${Math.round(gap.normal_seconds / 60)}` : null;
  const parts = [`${status.trains_running} trains running`, every && normal ? `${every} (${normal})` : every];
  if (status.worse_than_usual) return { text: `Slower than usual · ${parts.filter(Boolean).join(" · ")}`, flag: true };
  if (!status.trains_running) return { text: "Not running now", flag: false };
  return { text: parts.filter(Boolean).join(" · "), flag: false };
}

// near: where you tapped, or the middle of the map. The bikes are at the line's closest station.
function openLines(lineIds, near = map.getCenter()) {
  closePanel();
  const connections = connectionsBlock();
  highlighted = lineIds;
  applyLineEmphasis();
  const list = element("ul", { class: "line-list" });
  for (const id of lineIds) {
    const status = statuses[id];
    const summary = lineSummary(status);
    list.append(element("li", { class: `line-item${summary.flag ? " flagged" : ""}` },
      badge(id, status?.label),
      element("div", {}, element("p", { class: "line-name", text: status?.name ?? "" }), element("p", { class: "line-state", text: summary.text })),
      element("a", { class: "panel-link", href: `/lines/${encodeURIComponent(id)}`, text: "LINE PAGE →" })));
  }
  const title = lineIds.length > 1 ? lineIds.join(" · ") : (statuses[lineIds[0]]?.name ?? lineIds[0]).toUpperCase();
  infoPanel.replaceChildren(panelHead(lineIds.length > 1 ? "LINES ON THIS TRACK" : "LINE", title), list, connections.node);
  infoPanel.hidden = false;

  function connect() {
    const troubled = troubledLines(lineIds, statuses, flagged);
    const stop = closestStop([near.lng, near.lat], stationPoints, troubled);
    const stops = stationPoints.filter((station) => station.properties.lines.some((id) => troubled.includes(id)));
    connections.update({ troubled, stops, near: stop, bikeTitle: `Bikes near ${stop?.properties.name}` }); // the list above already says what's wrong
  }
  panelTimer = setInterval(connect, 30_000);
  connect();
}

const nyTime = new Intl.DateTimeFormat("en-US", { timeZone: "America/New_York", hour: "numeric", minute: "2-digit" });

async function openBikeStation(index) {
  const station = bikes.station(index);
  if (!station) return;
  closePanel();
  const [id, name, , , capacity, region] = station;
  const body = element("div", { class: "bike-body" }, element("p", { class: "muted", text: "Loading…" }));
  infoPanel.replaceChildren(panelHead(region === "New York" ? "BIKE STATION" : `BIKE STATION · ${region.toUpperCase()}`, name), body);
  infoPanel.hidden = false;
  infoPanel.dataset.kind = "bikes";

  async function load() {
    try {
      const data = await getJSON(`/api/bikes/stations/${encodeURIComponent(id)}`);
      const number = (value, label, kind) => element("div", { class: `bike-number bike-${kind}` },
        element("span", { class: "bike-count", text: String(value) }), element("span", { class: "bike-label", text: label }));
      const nodes = [
        element("p", { class: `bike-state state-${data.state}` }, element("i", { class: "bike-dot" }), STATE_WORDS[data.state]),
        element("div", { class: "bike-numbers" },
          number(data.classic, data.classic === 1 ? "classic bike" : "classic bikes", "classic"),
          number(data.ebikes, data.ebikes === 1 ? "e-bike" : "e-bikes", "ebike"),
          number(data.docks, data.docks === 1 ? "free dock" : "free docks", "dock")),
      ];
      if (data.state === "closed") {
        nodes.push(element("p", { text: "This station isn't renting or taking bikes back right now, so it's left out of the area colors." }));
      } else if (data.usual_bikes != null) {
        const usual = Math.round(data.usual_bikes);
        nodes.push(element("p", { class: "bike-usual", text: data.compared_to_usual === "about usual"
          ? `About usual for this hour (usually ${usual}).`
          : `${data.compared_to_usual.replace(/^./, (c) => c.toUpperCase())} for this hour: usually about ${usual} bikes.` }));
      }
      const reported = data.reported_at ? new Date(data.reported_at) : null;
      nodes.push(element("p", { class: `bike-age${data.stale ? " stale" : ""}`, text: data.stale
        ? `Bike data is ${oldText(data.age_seconds)}: not live right now.`
        : `Station reported at ${reported ? nyTime.format(reported) : "an unknown time"} · data ${agoText(data.age_seconds)} · ${capacity} docks in all` }));
      nodes.push(element("p", { class: "panel-note", text: BIKE_CREDIT }));
      body.replaceChildren(...nodes);
    } catch (error) {
      body.replaceChildren(element("p", { class: "muted", text: error.status === 404 ? "This station isn't in the data right now." : "Couldn't load. Trying again…" }));
    }
  }
  panelTimer = setInterval(load, 30_000);
  await load();
}

// The panel for events.js and buses.js, with a function that refreshes what's in it.
const eventPanel = {
  open(kind, kicker, title, body, refresh = null, every = 30_000) {
    closePanel();
    infoPanel.replaceChildren(panelHead(kicker, title), body);
    infoPanel.hidden = false;
    infoPanel.scrollTop = 0;
    infoPanel.dataset.kind = kind;
    if (kind.startsWith("event")) $("#events-button").setAttribute("aria-expanded", "true");
    if (refresh) panelTimer = setInterval(refresh, every);
  },
  close: closePanel,
  still: () => reducedMotion.matches,
  covered: () => innerHeight - infoPanel.offsetTop, // on a phone the panel lies at the bottom
};

function openWeather() {
  if (!weather?.data) return;
  closePanel();
  const { title, nodes } = weather.panelContent();
  infoPanel.replaceChildren(panelHead(world === "underground" ? "ABOVE GROUND" : "WEATHER", title), ...nodes);
  infoPanel.hidden = false;
  infoPanel.dataset.kind = "weather";
  skyChip.setAttribute("aria-expanded", "true");
}

// The small line under the status: how old the bike and radar data are, and
// a clear warning when either is too old to call live.
function renderDataNote() {
  const note = $("#data-note");
  const parts = [];
  let stale = false;
  if (world === "street") {
    const b = dataNotes.bikes;
    if (shown.bikes && b?.stale) {
      parts.push(`BIKE DATA ${oldText(b.age).toUpperCase()} · NOT LIVE`);
      stale = true;
    }
    if (dataNotes.buses?.text) {
      parts.push(dataNotes.buses.text);
      stale ||= dataNotes.buses.stale;
    }
    const r = shown.weather ? dataNotes.radar : null;
    if (r?.stale) {
      parts.push(`RADAR ${r.old.toUpperCase()} · NOT LIVE`);
      stale = true;
    } else if (r?.wet) {
      parts.push(`RADAR ${r.ago.toUpperCase()}`);
    }
  }
  note.textContent = parts.join(" · ");
  note.hidden = parts.length === 0;
  note.classList.toggle("stale", stale);
}

async function toggleCorridors(on = !corridors?.view) {
  if (!corridors || switching) return;
  if (on && world !== "street") await switchWorld(); // buses drive up there
  if (on) return corridors.openAll();
  if (infoPanel.dataset.kind === "corridors") closePanel();
  corridors.show(false);
}

function togglePanel(panel, button) {
  const open = panel.hidden;
  closePanel(); // one panel at a time
  panel.hidden = !open;
  button?.setAttribute("aria-expanded", String(open));
}

// --- clicks on the map ----------------------------------------------------------------

function parseList(value) {
  if (Array.isArray(value)) return value;
  try {
    return JSON.parse(value);
  } catch {
    return [];
  }
}

map.on("click", (event) => {
  const { x, y } = event.point;
  const box = [[x - 10, y - 10], [x + 10, y + 10]];
  const eventLayers = EVENT_LAYERS.filter((id) => map.getLayer(id) && map.getLayoutProperty(id, "visibility") === "visible");
  const happening = map.queryRenderedFeatures([[x - 4, y - 4], [x + 4, y + 4]], { layers: eventLayers })[0]; // drawn on top, so tapped first
  if (happening) return events.open(happening);
  const prefix = WORLD_PREFIX[world];
  const stationLayers = [`${prefix}stations`, `${prefix}station-labels`].filter((id) => map.getLayer(id));
  const station = map.queryRenderedFeatures(box, { layers: stationLayers })[0];
  if (station) return openStation(station.properties.id, station.properties.name);
  const corridor = corridors?.view ? corridors.at(event.point) : null;
  if (corridor) return corridors.open(corridor);
  const bus = world === "street" ? buses?.layer.busAt(event.point) : null;
  if (bus) return buses.openBus(bus);
  if (world === "street" && bikes) {
    const bikeLayers = CLICKABLE_LAYERS.filter((id) => map.getLayoutProperty(id, "visibility") === "visible");
    const nearest = closestFeature(map.queryRenderedFeatures(box, { layers: bikeLayers }), event.point);
    if (nearest && map.getZoom() >= 13.9) return openBikeStation(nearest.properties.i);
    const busStop = shown.buses && map.getZoom() >= STOPS_FROM_ZOOM && closestFeature(map.queryRenderedFeatures(box, { layers: [STOP_LAYER] }), event.point);
    if (busStop) return buses.openStop(busStop.properties.id, busStop.properties.name);
    const area = map.getLayoutProperty(AREA_LAYER, "visibility") === "visible" && map.getZoom() < 13.9
      ? map.queryRenderedFeatures(event.point, { layers: [AREA_LAYER] })[0] : null;
    if (area) {
      closePanel();
      return map.easeTo({ center: event.lngLat, zoom: 15, duration: reducedMotion.matches ? 0 : 900 });
    }
  }
  const lineLayers = (world === "underground" ? ["ug-line-leds", "ug-line-core"] : ["st-line"]).filter((id) => map.getLayer(id));
  const track = map.queryRenderedFeatures(box, { layers: lineLayers })[0];
  if (track) return openLines(parseList(track.properties.lines), event.lngLat);
  const quiet = world === "street" ? corridors?.at(event.point) : null;
  if (quiet) return corridors.open(quiet);
  closePanel();
});

function closestFeature(features, point) {
  let best = null;
  for (const feature of features) {
    const [lng, lat] = feature.geometry.coordinates;
    const at = map.project([lng, lat]);
    const distance = Math.hypot(at.x - point.x, at.y - point.y);
    if (!best || distance < best.distance) best = { feature, distance };
  }
  return best?.feature ?? null;
}

for (const id of ["ug-stations", "st-stations", "ug-line-leds", "st-line", ...CLICKABLE_LAYERS, AREA_LAYER]) {
  map.on("mouseenter", id, () => (map.getCanvas().style.cursor = "pointer"));
  map.on("mouseleave", id, () => (map.getCanvas().style.cursor = ""));
}

// --- street level: a few big stations show their next trains -------------------------

const HUBS = [
  ["127", "Times Sq"],
  ["631", "Grand Central"],
  ["R20", "Union Sq"],
  ["A38", "Fulton St"],
  ["A24", "Columbus Circle"],
  ["235", "Atlantic Av"],
];
const hubChips = new Map(); // station id -> {marker, times}
let hubTimer = null;

function makeHubChips(stations) {
  const byId = new Map(stations.features.map((f) => [f.properties.id, f]));
  for (const [id, short] of HUBS) {
    const feature = byId.get(id);
    if (!feature) continue;
    const times = element("span", { class: "chip-times", text: "…" });
    const chip = element("button", { class: "chip", type: "button", "aria-label": `${feature.properties.name}: next trains` },
      element("span", { class: "chip-name", text: short }), times);
    chip.addEventListener("click", (event) => {
      event.stopPropagation();
      openStation(id, feature.properties.name);
    });
    const marker = new Marker({ element: chip, anchor: "bottom", offset: [0, -10] })
      .setLngLat(feature.geometry.coordinates);
    hubChips.set(id, { marker, times });
  }
}

async function refreshHubs() {
  clearTimeout(hubTimer);
  if (world !== "street" || document.hidden) return;
  for (const [id, { times }] of hubChips) {
    try {
      const data = await getJSON(`/api/stations/${encodeURIComponent(id)}/arrivals`);
      const soonest = [];
      // The next train per line, skipping ones already in the station: a chip
      // full of "now" says little.
      for (const arrival of data.arrivals) {
        if (soonest.length === 3) break;
        if (arrival.minutes >= 1 && !soonest.some((a) => a.line === arrival.line)) soonest.push(arrival);
      }
      times.replaceChildren(...soonest.map((a) =>
        element("span", { class: "chip-time" }, badge(a.line, a.label), element("span", { text: `${a.minutes}′` }))));
    } catch {
      /* keep what we showed last */
    }
  }
  tuckHubs(); // the new times may have made a chip wider
  hubTimer = setTimeout(refreshHubs, 60_000);
}

function showHubs() {
  for (const { marker } of hubChips.values()) {
    if (world === "street") marker.addTo(map);
    else marker.remove();
  }
  if (world === "street") {
    refreshHubs();
    tuckHubs();
  } else clearTimeout(hubTimer);
}

// Live-times chips never sit under the HUD: one peeking out from behind the
// weather chip looks broken. As the map moves, a chip that touches a control
// fades out (and can't be tapped) until it's back in the open.
const HUD = ".brand, .hud-actions > *, #sky-chip:not([hidden]), .hud-bottom > :not([hidden]), "
  + ".panel:not([hidden]), #install-hint:not([hidden]), .maplibregl-ctrl";
let eventPlaces = [];
let hudRects = [];
let hudMeasured = 0;

// A chip at a station with an event floats above the event's marker instead of on it.
function liftHubs(places) {
  eventPlaces = places;
  for (const { marker } of hubChips.values()) {
    const { lng, lat } = marker.getLngLat();
    const event = world === "street" && shown.events && places.some((at) => kmBetween([lng, lat], at) < 0.2);
    marker.setOffset([0, event ? -98 : -10]); // above the balloon, tonight's bigger one too
  }
}

const CHIPS_FROM_ZOOM = 11.8; // further out they'd cover the borough names

function touches(a, b, margin = 6) {
  return a.left < b.right + margin && a.right > b.left - margin && a.top < b.bottom + margin && a.bottom > b.top - margin;
}

function tuckHubs() {
  if (world !== "street") return;
  const now = performance.now();
  // The HUD rarely changes, so measure it at most twice a second.
  if (now - hudMeasured > 500) {
    hudRects = [...document.querySelectorAll(HUD)].map((e) => e.getBoundingClientRect()).filter((r) => r.width && r.height);
    hudMeasured = now;
  }
  // Zoomed out the chips would also cover each other: the first in HUBS wins.
  const taken = [...hudRects];
  const tooFar = map.getZoom() < CHIPS_FROM_ZOOM;
  for (const { marker } of hubChips.values()) {
    const chip = marker.getElement();
    const box = chip.getBoundingClientRect();
    const hidden = tooFar || taken.some((r) => touches(box, r));
    chip.classList.toggle("under-hud", hidden);
    if (!hidden) taken.push(box);
  }
}

// --- live data -----------------------------------------------------------------------

let trainsTimer = null;
let statusTimer = null;

async function refreshTrains() {
  clearTimeout(trainsTimer);
  let wait = 20;
  try {
    const payload = await getJSON("/api/map/trains");
    trains?.update(payload);
    wait = payload.refresh_seconds || 20;
    $("#status-text").textContent = `${payload.trains.length} TRAINS LIVE`;
  } catch (error) {
    $("#status-text").textContent = error.status === 503 ? "THE MAP IS BEING PREPARED…" : "LIVE DATA PAUSED · RETRYING";
    wait = 30;
  }
  if (!document.hidden) trainsTimer = setTimeout(refreshTrains, wait * 1000);
}

function renderFlags() {
  const holder = $("#flags");
  holder.replaceChildren(...flagged.map((id) => {
    const status = statuses[id];
    const summary = lineSummary(status);
    if (!summary.flag) summary.text = "Demo warning"; // only reachable with ?dev&flag=
    const chip = element("button", { class: "flag", type: "button", title: summary.text },
      badge(id, status?.label), element("span", { text: summary.text.split(" · ")[0].toUpperCase() }));
    chip.addEventListener("click", () => openLines([id]));
    return chip;
  }));
}

async function refreshStatus() {
  clearTimeout(statusTimer);
  try {
    const data = await getJSON("/api/lines");
    statuses = Object.fromEntries(data.lines.map((line) => [line.id, line]));
    flagged = data.lines.filter((line) => line.worse_than_usual || line.no_trains_too_long).map((line) => line.id);
    flagged.push(...demoFlags.filter((id) => statuses[id] && !flagged.includes(id)));
    applyLineEmphasis();
    renderFlags();
  } catch {
    /* keep the last known state; try again next minute */
  }
  if (!document.hidden) statusTimer = setTimeout(refreshStatus, 60_000);
}

// --- animation -----------------------------------------------------------------------

let lastPaint = 0;

function frame(time) {
  if (document.hidden) return; // the browser stops calling us anyway; restarted on "visible"
  // Low graphics: about 30 frames a second is plenty.
  if (graphics === "high" || time - lastPaint > 30) {
    lastPaint = time;
    water?.tick(time);
    const flowing = corridors?.tick(time);
    if (flowing || (trains && shown.trains) || buses?.animating || weather?.animating || water?.animating) map.triggerRepaint();
    if (flagged.length && !reducedMotion.matches) {
      // Problem lines breathe slowly instead of blinking.
      const pulse = 0.5 + 0.5 * Math.sin((time / 2200) * Math.PI * 2);
      for (const id of ["ug-line-warning", "st-line-warning"]) {
        if (map.getLayoutProperty(id, "visibility") !== "none") map.setPaintProperty(id, "line-opacity", 0.25 + 0.55 * pulse);
      }
    }
  }
  requestAnimationFrame(frame);
}

document.addEventListener("visibilitychange", () => {
  if (document.hidden) {
    clearTimeout(trainsTimer);
    clearTimeout(statusTimer);
    clearTimeout(hubTimer);
    bikes?.pause();
    buses?.pause();
    weather?.pause();
    events?.pause();
  } else {
    refreshTrains();
    refreshStatus();
    refreshHubs();
    bikes?.resume();
    buses?.resume();
    weather?.refresh();
    events?.resume();
    requestAnimationFrame(frame);
  }
});

// --- controls ------------------------------------------------------------------------

$("#world-switch").addEventListener("click", switchWorld);
$("#events-button").addEventListener("click", () => {
  if (["events", "event"].includes(infoPanel.dataset.kind)) closePanel();
  else if (events) events.openList();
  else openListWhenReady = true; // tapped while the map is still loading
});
$("#corridors-button").addEventListener("click", () => toggleCorridors());
$("#corridors-exit").addEventListener("click", () => toggleCorridors(false));
$("#corridors-open").addEventListener("click", () => toggleCorridors(true));
skyChip.addEventListener("click", () => (infoPanel.dataset.kind === "weather" ? closePanel() : openWeather()));
$("#about-button").addEventListener("click", (e) => togglePanel($("#about-panel"), e.currentTarget));
$("#estimates-note").addEventListener("click", () => togglePanel($("#about-panel"), $("#about-button")));
$("#settings-button").addEventListener("click", (e) => togglePanel($("#settings-panel"), e.currentTarget));
$("#about-panel [data-close]").addEventListener("click", () => togglePanel($("#about-panel"), $("#about-button")));
for (const button of document.querySelectorAll("#settings-panel [data-gfx]")) {
  button.addEventListener("click", () => {
    graphics = button.dataset.gfx;
    store("nycpulse.graphics", graphics);
    applyGraphics();
  });
}
for (const box of document.querySelectorAll("#settings-panel [data-layer]")) {
  box.checked = shown[box.dataset.layer];
  box.addEventListener("change", () => {
    shown[box.dataset.layer] = box.checked;
    store(LAYERS_KEY, writeLayers(shown));
    applyWorld();
    hudMeasured = 0; // the weather chip may have come or gone
    tuckHubs();
  });
}
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape") {
    closePanel();
    $("#about-panel").hidden = true;
    $("#settings-panel").hidden = true;
  }
});

if (showTastePanel) {
  const panel = $("#taste-panel");
  panel.hidden = false;
  const showUrl = () => {
    const url = new URL(location.href);
    url.searchParams.delete("dev");
    url.searchParams.set("look", Object.keys(LOOK_CHOICES).map((kind) => look[kind]).join(","));
    history.replaceState(null, "", url);
    $("#taste-url").textContent = `?look=${url.searchParams.get("look")}`;
  };
  for (const select of panel.querySelectorAll("select")) {
    select.value = look[select.dataset.look];
    select.addEventListener("change", () => {
      look[select.dataset.look] = select.value;
      applyWorld();
      showUrl();
    });
  }
  showUrl();
}

// --- start ---------------------------------------------------------------------------

tickClock();
setInterval(tickClock, 10_000);
registerServiceWorker();
fitInstalledScreen();
if (isInstalled()) document.body.dataset.installed = "true";

map.once("load", async () => {
  if (innerWidth < 640) {
    // On phones the credits fold behind the (i) button (they're also in About).
    document.querySelector(".maplibregl-ctrl-attrib")?.classList.remove("maplibregl-compact-show");
  }
  bikes = new Bikes(map, {
    getJSON,
    beforeLayer: "st-stations", // subway stations stay on top
    onAge: (info) => {
      dataNotes.bikes = info.error ? dataNotes.bikes : info;
      renderDataNote();
    },
  });
  buses = new Buses(map, {
    getJSON, el: element, panel: eventPanel, before: "st-stations", stopsBefore: "st-buildings", // stops lie on the street, behind the houses
    onAge: (info) => {
      dataNotes.buses = info;
      renderDataNote();
    },
  });
  map.on("mouseenter", STOP_LAYER, () => (map.getCanvas().style.cursor = "pointer"));
  map.on("mouseleave", STOP_LAYER, () => (map.getCanvas().style.cursor = ""));
  corridors = new Corridors(map, {
    getJSON, el: element, panel: eventPanel, before: "st-buildings", top: "st-stations",
    onView: applyWorld,
  });
  for (const id of [CORRIDOR_LAYERS.tap, CORRIDOR_LAYERS.quiet]) {
    map.on("mouseenter", id, () => (map.getCanvas().style.cursor = "pointer"));
    map.on("mouseleave", id, () => (map.getCanvas().style.cursor = ""));
  }
  weather = new Weather(map, {
    getJSON,
    before: "st-stations", // shade and rain fall on the city, under the stations you tap
    chip: skyChip,
    demo: showTastePanel ? params.get("sky") : null, // dev only: ?dev&sky=rain|snow|cloudy|clear
    onUpdate: (info) => {
      dataNotes.radar = info.missing ? null : info;
      renderDataNote();
    },
  });
  map.on("moveend", () => {
    weather.draw(); // the shadows follow the forecast for where the map is looking
    weather.updateChip();
    hudMeasured = 0; // the chip's text may have changed its size
    setTimeout(tuckHubs, 60); // once the chips have moved along
  });
  map.on("move", tuckHubs);
  addEventListener("resize", () => { hudMeasured = 0; tuckHubs(); });
  events = new Events(map, {
    getJSON, el: element, badge, panel: eventPanel,
    stations: () => stationPoints, bikes: () => bikes, buses: () => buses, weather: () => weather.data,
    onCount: (tonight, places) => {
      liftHubs(places);
      $("#events-count").textContent = tonight || "";
      $("#events-label").textContent = tonight ? "TONIGHT" : "EVENTS";
    },
  });
  for (const id of EVENT_LAYERS) {
    map.on("mouseenter", id, () => (map.getCanvas().style.cursor = "pointer"));
    map.on("mouseleave", id, () => (map.getCanvas().style.cursor = ""));
  }
  water = new Water(map, { before: "st-shore" });
  applyGraphics();
  if (corridorLink === "all") corridors.openAll();
  else if (corridorLink) corridors.open(corridorLink, { fly: true });
  refreshStatus();
  weather.refresh();
  events.load().then(() => {
    if (openListWhenReady && infoPanel.hidden) events.openList();
  });
  city = new City(map, { getJSON, buildingsBefore: "st-buildings", canopyBefore: "st-line", treesBefore: weather.sky.id }); // the shade falls on the trees too
  city.load().then((loaded) => {
    if (loaded) applyWorld();
  });
  try {
    const [lines, stations] = await Promise.all([getJSON("/api/map/lines"), getJSON("/api/map/stations")]);
    map.getSource("subway").setData(lines);
    map.getSource("stations").setData(stations);
    trains = new TrainsLayer(new Track(lines, stations), lines.lines);
    makeHubChips(stations);
    liftHubs(eventPlaces);
    map.addLayer(trains, "ug-station-labels");
    stationPoints = stations.features;
    applyWorld();
    await refreshTrains();
  } catch (error) {
    $("#status-text").textContent = error.status === 503 ? "THE MAP IS BEING PREPARED… TRY AGAIN IN A FEW MINUTES" : "COULDN'T LOAD THE SUBWAY";
  }
  requestAnimationFrame(frame);
  setupInstallHint($("#install-hint"));
});
