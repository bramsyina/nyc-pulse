// What's on in New York, and how to get there right now.
//
// /api/events is one list for the next two weeks. This file puts it on the map
// (glossy markers at street level, LED signs at the nearest station underground)
// and fills two panels: the Tonight list and one event with its nearest trains,
// bikes and weather. The thinking (which events, sorting, wording) is in whatson.js.
//
// Titles, places and links come from outside: they only ever go in as text
// (textContent), and a link only when it's https. The server already checked it
// against its list of official sites.
//
// Your location: only after you tap "Nearby", only in this file's memory. It's
// never sent or stored.

import { addMarkerImages, addSignImages, CATEGORY_COLORS, COUNT_LIFT, drawShape } from "./eventart.js";
import { kmBetween } from "./fields.js";
import {
  addDays, alsoText, byDistance, byTime, forecastFor, milesText, nearest, nextPerDirection, oncePerSeries, pick, quietNote, RANGES, stationSigns, timeText, walkMinutes, whenText,
} from "./whatson.js";

export const EVENT_CREDIT = "Events: NYC Parks and NYC Open Data. Not affiliated.";
const STREET_LAYERS = ["st-events-glow", "st-events", "st-events-count", "st-events-when"];
const SIGN_LAYER = "ug-events";
export const EVENT_LAYERS = ["st-events", SIGN_LAYER];
const RELOAD_MS = 20 * 60_000;
const FAR_FROM_NEW_YORK_KM = 60;
const EMPTY = { type: "FeatureCollection", features: [] };
const TONIGHT = ["boolean", ["get", "tonight"], false];
const IS_GROUP = ["has", "point_count"];
const GROUP_TONIGHT = ["all", IS_GROUP, [">", ["get", "tonights"], 0]];
const BRIGHT = ["any", TONIGHT, GROUP_TONIGHT];

// Tonight's special events are big and glow, other days are smaller, routine classes
// and long-running displays smallest (also tonight's: a Zumba class isn't the headline).
const size = (scale) => ["*", scale, ["case", BRIGHT, 1.35, IS_GROUP, 0.95, ["boolean", ["get", "quiet"], false], 0.7, 0.88]];

const walk = (km) => `about ${walkMinutes(km)} min walk`;

/** One bike station in a panel: "5 bikes · 12 free docks · E 7 St & Avenue A · about 3 min walk". */
export function bikeRow(el, { item, km }) {
  return el("p", { class: "ev-bike" }, el("strong", { text: `${item.bikes} ${item.bikes === 1 ? "bike" : "bikes"}` }),
    ` · ${item.docks} free ${item.docks === 1 ? "dock" : "docks"} · ${item.name} · ${walk(km).replaceAll(" ", "\u00a0")}`); // the walk stays on one line
}

export class Events {
  constructor(map, { getJSON, el, badge, panel, stations, bikes, buses, weather, onCount }) {
    Object.assign(this, { map, getJSON, el, badge, panel, stations, bikes, buses, weather, onCount });
    this.data = null;
    this.loadedAt = 0;
    this.filters = { range: "today", category: "", borough: "", sort: "time" };
    this.me = null; // [lng, lat], only after a tap on "Nearby"
    this.settings = { style: "balloons", world: "underground", visible: true };

    map.addSource("events", {
      type: "geojson", data: EMPTY, attribution: EVENT_CREDIT,
      // Busy spots become one marker with a number, also when fully zoomed in.
      cluster: true, clusterRadius: 42, clusterMaxZoom: 18, clusterProperties: { tonights: ["+", ["case", TONIGHT, 1, 0]] },
    });
    map.addSource("event-signs", { type: "geojson", data: EMPTY, attribution: EVENT_CREDIT });
    addMarkerImages(map, "balloons");
    addSignImages(map);
    const hidden = { visibility: "none" };
    map.addLayer({
      id: "st-events-glow", type: "circle", source: "events", filter: BRIGHT, layout: hidden,
      paint: {
        "circle-color": "#ffd84d", "circle-blur": 0.9, "circle-opacity": 0.85, "circle-pitch-alignment": "map",
        "circle-radius": ["interpolate", ["linear"], ["zoom"], 10, 16, 14, 38, 17.5, 56],
      },
    });
    map.addLayer({
      id: "st-events", type: "symbol", source: "events",
      layout: {
        ...hidden, "icon-anchor": "bottom", "icon-allow-overlap": true, "icon-ignore-placement": true,
        "icon-size": ["interpolate", ["linear"], ["zoom"], 10, size(0.7), 14, size(1), 17, size(1.3)],
        "symbol-sort-key": ["case", BRIGHT, 2, IS_GROUP, 1, 0],
      },
      paint: { "icon-opacity": ["case", BRIGHT, 1, 0.92] },
    });
    map.addLayer({
      id: "st-events-count", type: "symbol", source: "events", filter: IS_GROUP,
      layout: {
        ...hidden, "text-field": ["to-string", ["get", "point_count"]], "text-font": ["Nunito ExtraBold"],
        "text-allow-overlap": true, "text-ignore-placement": true, "symbol-sort-key": ["case", BRIGHT, 1, 0],
      },
      paint: { "text-color": "#ffffff" },
    });
    // Tonight's start time under the marker, so you see at a glance what's on tonight.
    map.addLayer({
      id: "st-events-when", type: "symbol", source: "events", filter: BRIGHT, minzoom: 12.5,
      layout: {
        ...hidden, "text-field": ["case", IS_GROUP, "TONIGHT", ["get", "when"]], "text-font": ["Nunito ExtraBold"],
        "text-size": ["interpolate", ["linear"], ["zoom"], 12.5, 11, 16, 15], "text-anchor": "top", "text-offset": [0, 0.15], "text-padding": 0,
        "text-allow-overlap": true, "text-ignore-placement": true,
      },
      paint: { "text-color": "#c81e3c", "text-halo-color": "#ffffff", "text-halo-width": 2.2 },
    });
    map.addLayer({
      id: SIGN_LAYER, type: "symbol", source: "event-signs",
      layout: {
        ...hidden, "text-field": ["get", "text"], "text-font": ["Doto Bold"], "text-letter-spacing": 0.05, "text-max-width": 20,
        "text-size": ["interpolate", ["linear"], ["zoom"], 10, ["case", TONIGHT, 10, 8.5], 15, ["case", TONIGHT, 14.5, 12]],
        "text-anchor": "bottom", "text-offset": [0, -1], "text-padding": 3,
        "icon-image": ["case", TONIGHT, "ev-sign-tonight", "ev-sign"], "icon-text-fit": "both", "icon-text-fit-padding": [1, 3, 1, 3],
        "symbol-sort-key": ["get", "order"], // tonight first: when signs would overlap, it wins
      },
      paint: { "text-color": ["case", TONIGHT, "#ffd27a", "#c98f35"], "text-opacity": ["case", TONIGHT, 1, 0.9], "icon-opacity": 0.95 },
    });
  }

  // --- data ------------------------------------------------------------------------------

  async load() {
    clearTimeout(this.timer);
    try {
      this.data = await this.getJSON("/api/events");
      this.loadedAt = Date.now();
      this.failed = false;
      this.draw();
    } catch {
      this.failed = !this.data; // keep showing what we had
    }
    if (!document.hidden) this.timer = setTimeout(() => this.load(), this.data ? RELOAD_MS : 60_000);
  }

  pause() {
    clearTimeout(this.timer);
  }

  resume() {
    if (Date.now() - this.loadedAt > RELOAD_MS / 2) this.load();
    else this.timer = setTimeout(() => this.load(), RELOAD_MS);
  }

  configure({ world, style, visible = true }) {
    this.settings = { world, style, visible };
    addMarkerImages(this.map, style);
    for (const id of STREET_LAYERS) this.map.setLayoutProperty(id, "visibility", world === "street" && visible ? "visible" : "none");
    this.map.setLayoutProperty(SIGN_LAYER, "visibility", world === "underground" && visible ? "visible" : "none");
    this.map.setLayoutProperty("st-events", "icon-image", ["concat", `ev-${style}-`, ["case", IS_GROUP, "group", ["get", "category"]]]);
    // The number sits inside the marker, so its offset (in text heights) follows the marker's size.
    this.map.setLayoutProperty("st-events-count", "text-size", ["interpolate", ["linear"], ["zoom"], 10, size(11.9), 14, size(17), 17, size(22.1)]);
    this.map.setLayoutProperty("st-events-count", "text-offset", [0, -COUNT_LIFT[style] / 17]);
    if (this.data) this.draw();
  }

  now() {
    return Date.now() / 1000;
  }

  chosen(filters = this.filters) {
    if (!this.data) return [];
    const { today, last_day: lastDay, events } = this.data;
    return oncePerSeries(pick(events, { ...filters, today, lastDay, now: this.now() }).sort(byTime), events);
  }

  draw() {
    const events = this.chosen();
    const features = events.filter((event) => event.lat != null).map((event) => ({
      type: "Feature", geometry: { type: "Point", coordinates: [event.lon, event.lat] },
      properties: { id: event.id, category: CATEGORY_COLORS[event.category] ? event.category : "community", tonight: Boolean(event.tonight && !event.quiet), quiet: Boolean(event.quiet),
        when: event.tonight && event.start ? timeText(event.start) : "" },
    }));
    this.map.getSource("events").setData({ type: "FeatureCollection", features });
    this.signs = stationSigns(events, this.stations(), this.data.today);
    this.map.getSource("event-signs").setData({ type: "FeatureCollection", features: this.signs.map((sign, i) => ({
      type: "Feature", geometry: { type: "Point", coordinates: sign.point },
      properties: { i, text: sign.text, tonight: sign.tonight, order: (sign.tonight ? 0 : 1000) + (sign.quiet ? 500 : 0) - sign.events.length },
    })) });
    this.onCount?.(this.chosen({ range: "today" }).filter((event) => event.tonight).length, features.map((feature) => feature.geometry.coordinates));
  }

  // --- taps on the map ----------------------------------------------------------------------

  async open(feature) {
    const { properties } = feature;
    if (feature.layer.id === SIGN_LAYER) {
      const sign = this.signs[properties.i];
      return sign.events.length === 1 ? this.openEvent(sign.events[0]) : this.openGroup(sign.events, `NEAR ${sign.name}`);
    }
    if (!properties.point_count) return this.openEvent(this.byId(properties.id));
    const leaves = await this.map.getSource("events").getClusterLeaves(properties.cluster_id, 300, 0);
    const events = leaves.map((leaf) => this.byId(leaf.properties.id)).filter(Boolean).sort(byTime);
    const zoom = await this.map.getSource("events").getClusterExpansionZoom(properties.cluster_id);
    this.openGroup(events, "HERE", zoom <= this.map.getMaxZoom() ? { center: feature.geometry.coordinates, zoom: zoom + 0.2 } : null);
  }

  byId(id) {
    return this.chosen().find((event) => event.id === id) ?? this.data.events.find((event) => event.id === id);
  }

  openGroup(events, where, closer = null) {
    const { el } = this;
    const body = el("div", {});
    if (closer) {
      const zoom = el("button", { class: "ev-link", type: "button", text: "ZOOM IN HERE" });
      zoom.addEventListener("click", () => { this.panel.close(); this.map.easeTo({ ...closer, duration: this.panel.still() ? 0 : 800 }); });
      body.append(zoom);
    }
    const again = () => this.openGroup(events, where, closer);
    body.append(this.rows(events, again));
    this.panel.open("events", `${events.length} EVENTS`, where.toUpperCase(), body);
  }

  // --- the Tonight list -------------------------------------------------------------------------

  openList() {
    const { el } = this;
    const body = el("div", { class: "ev-list" });
    this.panel.open("events", "WHAT'S ON", "NEW YORK CITY", body);
    const results = el("div", {});
    const note = el("p", { class: "ev-privacy", role: "status" });

    const ranges = el("div", { class: "segmented ev-ranges", role: "radiogroup", "aria-label": "Which days" });
    for (const [id, label] of Object.entries(RANGES)) {
      const button = el("button", { type: "button", role: "radio", "data-range": id, text: label });
      button.addEventListener("click", () => { this.filters.range = id; this.draw(); render(); });
      ranges.append(button);
    }
    const select = (name, first, options) => {
      const node = el("select", { "aria-label": first }, el("option", { value: "", text: first }),
        ...options.map(([value, text]) => el("option", { value, text })));
      node.value = this.filters[name];
      node.addEventListener("change", () => { this.filters[name] = node.value; this.draw(); render(); });
      return node;
    };
    const near = el("button", { type: "button", role: "radio", text: "Nearby" });
    const time = el("button", { type: "button", role: "radio", text: "By time" });
    time.addEventListener("click", () => { this.filters.sort = "time"; note.textContent = ""; render(); });
    near.addEventListener("click", () => this.locate(note, render));

    const render = () => {
      for (const button of ranges.children) button.setAttribute("aria-checked", String(button.dataset.range === this.filters.range));
      const nearby = this.filters.sort === "near" && this.me;
      near.setAttribute("aria-checked", String(Boolean(nearby)));
      time.setAttribute("aria-checked", String(!nearby));
      results.replaceChildren(...this.results(nearby));
    };
    body.append(ranges,
      el("div", { class: "ev-filters" },
        select("category", "All categories", Object.entries(this.data?.categories ?? {})),
        select("borough", "All boroughs", ["Manhattan", "Brooklyn", "Queens", "Bronx", "Staten Island"].map((name) => [name, name === "Bronx" ? "The Bronx" : name])),
        el("div", { class: "segmented ev-sort", role: "radiogroup", "aria-label": "Sort" }, time, near)),
      note, results);
    render();
  }

  // What's under the filters: a friendly note when it's quiet, then the events by day.
  results(nearby) {
    const { el } = this;
    if (!this.data) return [el("p", { class: "ev-note", text: this.failed ? "Couldn't load the events. We'll try again in a minute." : "Loading what's on…" })];
    const { today } = this.data;
    let events = this.chosen();
    const filtered = Boolean(this.filters.category || this.filters.borough);
    const nodes = [];
    const quiet = quietNote(events.length, { range: this.filters.range, filtered, tomorrowCount: this.chosen({ range: "tomorrow" }).length });
    if (quiet) nodes.push(el("p", { class: "ev-note", text: quiet }));
    if (this.data.stale) nodes.push(el("p", { class: "ev-note stale", text: "This list hasn't been updated since yesterday, so check before you go." }));
    const again = () => this.openList();
    if (nearby) {
      events = byDistance(events, this.me);
      nodes.push(this.rows(events, again));
    } else {
      // Headings: TONIGHT, then the rest of today, then one per day.
      const groups = new Map();
      for (const event of events) {
        const heading = event.tonight ? "Tonight" : event.day === today ? (this.anyTonight(events) ? "Also today" : "Today")
          : event.day === addDays(today, 1) ? "Tomorrow" : whenText({ ...event, start: null, tonight: false }, today, 0).replace(", time not given", "");
        if (!groups.has(heading)) groups.set(heading, []);
        groups.get(heading).push(event);
      }
      if (this.filters.range === "today" && !this.anyTonight(events) && events.length && !filtered) {
        nodes.push(el("p", { class: "ev-note", text: "Nothing starts this evening in the city's calendars, but this is on today:" }));
      }
      for (const [heading, list] of groups) nodes.push(el("h3", { class: `ev-day${heading === "Tonight" ? " tonight" : ""}`, text: heading }), this.rows(list, again));
    }
    nodes.push(el("p", { class: "panel-note", text: `${EVENT_CREDIT} Times are New York time. Check the organizer's page before you go.` }));
    return nodes;
  }

  anyTonight(events) {
    return events.some((event) => event.tonight);
  }

  rows(events, back) {
    const { el } = this;
    const { today } = this.data;
    return el("ul", { class: "ev-rows" }, ...events.map((event) => {
      const extra = [event.place, event.km != null ? `${milesText(event.km)} away` : event.lat == null ? "no exact spot" : "",
        event.more ? `+ ${event.more} more ${event.more === 1 ? "day" : "days"}` : ""].filter(Boolean).join(" · ");
      const row = el("button", { class: `ev-row${event.tonight ? " tonight" : ""}`, type: "button" }, this.icon(event.category),
        el("span", { class: "ev-text" }, el("span", { class: "ev-title", text: event.title }),
          el("span", { class: "ev-when", text: [whenText(event, today, this.now()), alsoText(event)].filter(Boolean).join(", ") }), el("span", { class: "ev-where", text: extra })),
        event.free ? el("span", { class: "ev-free", text: "Free" }) : null);
      row.addEventListener("click", () => this.openEvent(event, back));
      return el("li", {}, row);
    }));
  }

  icon(category) {
    const node = this.el("canvas", { class: "ev-icon", width: "72", height: "72", "aria-hidden": "true" });
    const ctx = node.getContext("2d");
    ctx.beginPath(); ctx.arc(36, 36, 35, 0, Math.PI * 2);
    ctx.fillStyle = CATEGORY_COLORS[category] ?? CATEGORY_COLORS.community;
    ctx.fill();
    drawShape(ctx, category, 36, 36, 20);
    return node;
  }

  // Only after a tap, only in memory: see the top of this file.
  locate(note, done) {
    if (!navigator.geolocation) {
      note.textContent = "This browser can't share a location.";
      return;
    }
    note.textContent = "Finding where you are…";
    navigator.geolocation.getCurrentPosition(({ coords }) => {
      const me = [coords.longitude, coords.latitude];
      const middle = this.map.getCenter().toArray();
      const away = kmBetween(me, [-73.97, 40.74]) > FAR_FROM_NEW_YORK_KM;
      this.me = away ? middle : me;
      this.filters.sort = "near";
      note.textContent = away ? "You're not in New York right now, so this is sorted from the middle of the map."
        : "Closest to you first. Your location stays in this browser: we don't send or save it.";
      done();
    }, () => {
      note.textContent = "No location, no problem: the list stays sorted by time.";
      this.filters.sort = "time";
      done();
    }, { maximumAge: 60_000, timeout: 10_000 });
  }

  // --- one event, and how to get there --------------------------------------------------------------

  openEvent(event, back = null) {
    if (!event) return;
    const { el } = this;
    const { today, categories, sources } = this.data;
    const now = this.now();
    const body = el("div", { class: "ev-event" });
    if (back) {
      const button = el("button", { class: "ev-link", type: "button", text: "← BACK TO THE LIST" });
      button.addEventListener("click", back);
      body.append(button);
    }
    body.append(el("p", { class: `ev-time${event.tonight ? " tonight" : ""}`, text: whenText(event, today, now) }));
    if (alsoText(event)) body.append(el("p", { class: "ev-small", text: `That day ${alsoText(event)}.` }));
    if (event.permit_hours && event.start) body.append(el("p", { class: "ev-small", text: "These are the permit's hours: they may include setting up." }));
    if (event.more) body.append(el("p", { class: "ev-small", text: `Also on ${event.more} more ${event.more === 1 ? "day" : "days"} in the next two weeks.` }));
    body.append(el("p", { class: "ev-place", text: [event.place, event.borough === "Bronx" ? "The Bronx" : event.borough].filter(Boolean).join(" · ") }));
    body.append(el("p", { class: "ev-tags" }, el("span", { class: "ev-tag", text: categories[event.category] ?? "Event" }),
      event.free ? el("span", { class: "ev-free", text: "Free" }) : null));
    const hour = forecastFor(event, this.weather()?.areas, now);
    if (hour) {
      body.append(el("p", { class: "ev-weather", text: `Weather ${event.start <= now ? "now" : `around ${timeText(event.start)}`}: ${hour.temp_f}°F, ${hour.text.toLowerCase()}`
        + (hour.rain_chance >= 10 ? `, ${hour.rain_chance}% chance of ${hour.condition === "snow" ? "snow" : "rain"}` : "") }));
    }
    const refreshers = [];
    if (event.lat != null) refreshers.push(this.trainsNearby(event, body), this.busesNearby(event, body), this.bikesNearby(event, body));
    else body.append(el("p", { class: "ev-note", text: "The permit doesn't say exactly where, so we don't show a pin or a route." }));
    if (typeof event.url === "string" && event.url.startsWith("https://")) {
      body.append(el("a", { class: "ev-more", href: event.url, target: "_blank", rel: "noopener noreferrer", text: "More info" }));
    }
    body.append(el("p", { class: "panel-note", text: `Source: ${event.sources.map((name) => sources[name] ?? name).join(" and ")}. Not affiliated.` }));
    const refresh = () => refreshers.forEach((run) => run());
    this.panel.open("event", "EVENT", event.title, body, refresh);
    refresh();
    if (event.lat != null && back) this.show(event);
  }

  // Bring the event into the part of the map the panel leaves free.
  show(event) {
    const phone = innerWidth <= 640;
    this.map.easeTo({
      center: [event.lon, event.lat], zoom: Math.max(this.map.getZoom(), this.settings.world === "street" ? 15.4 : 13.8),
      offset: phone ? [0, -innerHeight * 0.24] : [-innerWidth * 0.1, 0], duration: this.panel.still() ? 0 : 1100,
    });
  }

  trainsNearby(event, body) {
    const { el, badge } = this;
    const stations = nearest([event.lon, event.lat], this.stations(), (s) => s.geometry.coordinates, 3, 2.5);
    body.append(el("h3", { class: "ev-day", text: "Trains right now" }));
    if (!stations.length) {
      body.append(el("p", { class: "ev-small", text: "No subway station within walking distance." }));
      return () => {};
    }
    const blocks = stations.map(({ item, km }) => {
      const times = el("span", { class: "ev-trains", text: "…" });
      body.append(el("div", { class: "ev-stop" }, el("span", { class: "ev-stop-name", text: item.properties.name }), el("span", { class: "ev-small", text: walk(km) }), times));
      return { id: item.properties.id, times };
    });
    return () => blocks.forEach(async ({ id, times }) => {
      try {
        const { arrivals } = await this.getJSON(`/api/stations/${encodeURIComponent(id)}/arrivals`);
        const next = nextPerDirection(arrivals, 4).map((train) => el("span", { class: "ev-train" }, badge(train.line, train.label),
          el("span", { class: "ev-toward", text: train.headsign || "" }), el("strong", { text: train.minutes <= 0 ? "now" : `${train.minutes} min` })));
        times.replaceChildren(...(next.length ? next : ["No trains expected soon"]));
      } catch {
        times.textContent = "Couldn't load. Trying again…";
      }
    });
  }

  busesNearby(event, body) {
    const holder = this.el("div");
    body.append(holder);
    return () => this.buses()?.fillNearby(holder, [event.lon, event.lat]);
  }

  bikesNearby(event, body) {
    const { el } = this;
    const list = el("div", { class: "ev-bikes" }, el("p", { class: "ev-small", text: "…" }));
    body.append(el("h3", { class: "ev-day", text: "Bikes nearby" }), list);
    return async () => {
      try {
        const { stations, stale } = await this.bikes().current();
        const open = nearest([event.lon, event.lat], stations, (s) => [s.lon, s.lat], 3, 1.2);
        const lines = open.map((found) => bikeRow(el, found));
        if (stale) lines.unshift(el("p", { class: "ev-small stale", text: "The bike numbers aren't live right now." }));
        list.replaceChildren(...(open.length ? lines : [el("p", { class: "ev-small", text: "No Citi Bike station in service close by." })]));
      } catch {
        list.replaceChildren(el("p", { class: "ev-small", text: "Bike numbers aren't available right now." }));
      }
    };
  }
}
