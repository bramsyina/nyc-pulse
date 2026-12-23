// Live buses at street level: loading them, their stops, and the panels.
//
// Nobody can draw or download every bus in New York at once, so the map asks for squares:
// the buses in the squares you're looking at, and only when you're close enough to see them.
// How a bus moves is in busmotion.js, how it's drawn in buslayer.js.
//
// Names of stops and destinations come from outside: they only go in as text.

import { ageText, busAgeNote, squaresFor, usefulStops, whenAtStop } from "./busmotion.js";
import { BUSES_FROM_ZOOM, BusLayer } from "./buslayer.js";
import { kmBetween } from "./fields.js";
import { walkMinutes } from "./whatson.js";

export const BUS_CREDIT = "Bus data: MTA Bus Time and MTA GTFS. Not affiliated.";
export const STOP_LAYER = "st-bus-stops";
const BUS_SQUARE_ZOOM = 13; // the same as nyc_pulse/buses/cells.py
const STOP_SQUARE_ZOOM = 14;
const MOST_SQUARES = 8;
export const STOPS_FROM_ZOOM = 15.4;
const NEARBY_KM = 0.6; // about 9 minutes on foot
const TOO_FAR_KM = 6; // a tilted camera sees to the horizon; buses there are specks
const EMPTY = { type: "FeatureCollection", features: [] };

export class Buses {
  constructor(map, { getJSON, el, panel, before, stopsBefore, onAge }) {
    Object.assign(this, { map, getJSON, el, panel, onAge });
    this.settings = { world: "underground", visible: true, style: "toy", graphics: "high" };
    this.squares = new Map(); // "x/y" -> the last answer for that square
    this.stopSquares = new Map(); // "x/y" -> promise of its stops
    this.dataTime = null;
    this.notLive = false;
    this.clockOffset = 0;
    this.layer = new BusLayer();
    map.addSource("bus-stops", { type: "geojson", data: EMPTY, attribution: BUS_CREDIT });
    map.addLayer({
      id: STOP_LAYER, type: "circle", source: "bus-stops", minzoom: BUSES_FROM_ZOOM, layout: { visibility: "none" },
      paint: {
        "circle-radius": ["interpolate", ["linear"], ["zoom"], 15.4, 2.2, 17.5, 5.5],
        "circle-color": "#5a50b8", "circle-stroke-color": "#ffffff", "circle-stroke-width": ["interpolate", ["linear"], ["zoom"], 15.4, 1, 17.5, 2],
        // Invisible until 15.4, but there from the first bus on: a source's credit only shows while it's in use.
        "circle-opacity": ["interpolate", ["linear"], ["zoom"], 15.4, 0, 15.8, 0.85],
        "circle-stroke-opacity": ["interpolate", ["linear"], ["zoom"], 15.4, 0, 15.8, 0.85],
        "circle-pitch-alignment": "map",
      },
    }, stopsBefore);
    map.addLayer(this.layer, before);
    map.on("moveend", () => {
      clearTimeout(this.moved);
      this.moved = setTimeout(() => this.look(), 250);
    });
    this.noteTimer = setInterval(() => this.reportAge(), 10_000);
  }

  get on() {
    return this.settings.world === "street" && this.settings.visible;
  }

  get animating() {
    return this.on && this.layer.animating;
  }

  configure(settings) {
    const was = this.on;
    Object.assign(this.settings, settings);
    this.layer.configure({ visible: this.on, style: this.settings.style, graphics: this.settings.graphics });
    this.map.setLayoutProperty(STOP_LAYER, "visibility", this.on ? "visible" : "none");
    if (this.on !== was) this.look();
    this.reportAge();
  }

  // --- which squares, and when ---------------------------------------------------------------

  /** Points on the ground in view, the middle of the screen first. */
  inView() {
    const { width, height } = this.map.getContainer().getBoundingClientRect();
    const middle = this.map.getCenter().toArray();
    const spots = [];
    for (const down of [0.6, 0.97, 0.45, 0.8, 0.3, 0.18]) for (const across of [0.5, 0.02, 0.98, 0.25, 0.75]) spots.push([across * width, down * height]);
    const points = spots.map((spot) => this.map.unproject(spot).toArray());
    return [middle, ...points.filter((point) => kmBetween(point, middle) < TOO_FAR_KM)];
  }

  /** Called when the map moved or buses were switched on: load what's missing, drop the rest. */
  look() {
    clearTimeout(this.timer);
    if (!this.on || document.hidden || this.map.getZoom() < BUSES_FROM_ZOOM) return;
    const points = this.inView();
    this.wanted = squaresFor(points, BUS_SQUARE_ZOOM, MOST_SQUARES);
    for (const key of this.squares.keys()) if (!this.wanted.includes(key)) this.squares.delete(key);
    const missing = this.wanted.filter((key) => !this.squares.has(key));
    if (this.map.getZoom() >= STOPS_FROM_ZOOM) this.showStops(squaresFor(points, STOP_SQUARE_ZOOM, 6));
    this.load(missing);
  }

  async load(keys) {
    clearTimeout(this.timer);
    const answers = await Promise.all(keys.map((key) => this.getJSON(`/api/map/buses/${key}`).then((answer) => [key, answer], () => null)));
    const good = answers.filter(Boolean);
    for (const [key, answer] of good) if (this.wanted.includes(key)) this.squares.set(key, answer);
    const all = [...this.squares.values()];
    if (all.length) {
      const newest = all.reduce((a, b) => (b.now > a.now ? b : a));
      this.dataTime = newest.data_time;
      this.notLive = newest.not_live;
      const device = Date.now() / 1000;
      if (good.length) this.clockOffset = Math.abs(newest.now - device) > 90 ? newest.now - device : 0;
      if (good.length) this.layer.update(this.rows(all), newest.now);
      this.reportAge();
    }
    if (!this.on || document.hidden) return;
    clearTimeout(this.timer);
    // Ask again when the server expects news. A little spread, so visitors don't all come at once.
    const wait = good.length ? Math.min(...good.map(([, answer]) => answer.next_in)) : keys.length ? 30 : 15;
    this.timer = setTimeout(() => this.load(this.wanted), (Math.max(8, wait) + Math.random() * 3) * 1000);
  }

  /** Every bus once: around the edge of a square two answers can both have it. */
  rows(answers) {
    const newest = new Map();
    for (const { fields, buses } of answers) {
      for (const values of buses) {
        const row = Object.fromEntries(fields.map((field, i) => [field, values[i]]));
        if (!(newest.get(row.bus)?.at >= row.at)) newest.set(row.bus, row);
      }
    }
    return [...newest.values()];
  }

  pause() {
    clearTimeout(this.timer);
  }

  resume() {
    this.squares.clear(); // what we had is old; buses that moved on fade in at their new place
    this.look();
  }

  now() {
    return Date.now() / 1000 + this.clockOffset;
  }

  reportAge() {
    const showing = this.on && this.dataTime !== null && this.map.getZoom() >= BUSES_FROM_ZOOM;
    const age = showing ? this.now() - this.dataTime : null;
    this.onAge({ text: busAgeNote(age, this.notLive || age > 180), stale: this.notLive || age > 180 });
  }

  // --- stops ------------------------------------------------------------------------------------

  /** The stops of one square: [{id, name, lon, lat, routes}]. Asked once, they hardly change. */
  stopsIn(key) {
    if (!this.stopSquares.has(key)) {
      const loading = this.getJSON(`/api/map/bus-stops/${key}`)
        .then(({ stops }) => stops.map(([id, name, lon, lat, routes]) => ({ id, name, lon, lat, routes })));
      loading.catch(() => this.stopSquares.delete(key)); // try again next time
      this.stopSquares.set(key, loading);
    }
    return this.stopSquares.get(key);
  }

  async showStops(keys) {
    const lists = await Promise.all(keys.map((key) => this.stopsIn(key).catch(() => [])));
    const features = lists.flat().map((stop) => ({ type: "Feature", geometry: { type: "Point", coordinates: [stop.lon, stop.lat] }, properties: { id: stop.id, name: stop.name } }));
    this.map.getSource("bus-stops").setData({ type: "FeatureCollection", features });
  }

  /** The most useful stops around a point: [{id, name, km, ...}], closest first. */
  async stopsNear([lon, lat]) {
    const around = [[0, 0], [1, 0], [-1, 0], [0, 1], [0, -1], [1, 1], [-1, -1], [1, -1], [-1, 1]].map(([x, y]) => [lon + x * 0.005, lat + y * 0.004]);
    const lists = await Promise.all(squaresFor(around, STOP_SQUARE_ZOOM, 4).map((key) => this.stopsIn(key)));
    const close = lists.flat().map((stop) => ({ ...stop, km: kmBetween([lon, lat], [stop.lon, stop.lat]) }))
      .filter((stop) => stop.km <= NEARBY_KM).sort((a, b) => a.km - b.km);
    return usefulStops(close);
  }

  // --- panels ---------------------------------------------------------------------------------------

  badge(route) {
    return this.el("span", { class: "bus-badge", text: route });
  }

  nextRow(bus, now) {
    const { el } = this;
    return el("span", { class: "ev-train" }, this.badge(bus.route), el("span", { class: "ev-toward", text: bus.destination }), el("strong", { text: whenAtStop(bus, now) }));
  }

  ageLine(body) {
    const { el } = this;
    if (body.not_live) return el("p", { class: "ev-small stale", text: `Bus data is ${ageText(body.age_seconds)}: not live right now.` });
    return body.age_seconds > 60 ? el("p", { class: "ev-small", text: `Bus data is ${ageText(body.age_seconds)}.` }) : null;
  }

  /** "Buses nearby", for an event or a subway station with a problem. Fills `holder` and
      returns nothing; call it again to refresh. It hides itself when there's nothing to say. */
  async fillNearby(holder, point, title = "Buses nearby") {
    const { el } = this;
    try {
      const stops = await this.stopsNear(point);
      if (!stops.length) return holder.replaceChildren();
      const answer = await this.getJSON(`/api/map/bus-stops/next?ids=${stops.map((stop) => stop.id).join(",")}`);
      const next = new Map(answer.stops.map((stop) => [stop.id, stop.next]));
      const rows = stops.map((stop) => {
        const seen = new Set(); // the next bus per route, that says more than three of the same
        const soon = (next.get(stop.id) ?? []).filter((bus) => !seen.has(bus.route) && seen.add(bus.route)).slice(0, 3);
        return el("div", { class: "ev-stop" }, el("span", { class: "ev-stop-name", text: stop.name }),
          el("span", { class: "ev-small", text: `about ${walkMinutes(stop.km)} min walk` }),
          el("span", { class: "ev-trains" }, ...(soon.length ? soon.map((bus) => this.nextRow(bus, answer.now)) : [el("span", { text: `No bus on its way (${stop.routes.slice(0, 4).join(", ")})` })])));
      });
      holder.replaceChildren(el("h3", { class: "ev-day", text: title }), ...[this.ageLine(answer)].filter(Boolean), ...rows);
    } catch {
      if (!holder.childElementCount) holder.replaceChildren();
    }
  }

  /** Open a panel that refreshes itself: every 10 s while the arrival times are still on
      their way, every 30 s after that. draw() gets the answer and returns the nodes. */
  open(kind, kicker, title, url, draw) {
    const { el } = this;
    const body = el("div", { class: "bus-body" }, el("p", { class: "muted", text: "Loading…" }));
    let turns = 0;
    const load = async () => {
      if (turns > 0) {
        turns -= 1;
        return;
      }
      turns = 2;
      try {
        const answer = await this.getJSON(url);
        if (!answer.times_ready) turns = 0;
        body.replaceChildren(...draw(answer).filter(Boolean), el("p", { class: "panel-note", text: `${BUS_CREDIT} Times are estimates.` }));
      } catch (error) {
        const gone = error.status === 404;
        body.replaceChildren(el("p", { class: "muted", text: gone ? "This bus isn't in the live data any more." : "Couldn't load the buses. Trying again…" }));
        if (gone) this.layer.picked = null;
      }
    };
    this.panel.open(kind, kicker, title, body, load, 10_000);
    load();
  }

  openBus(number) {
    const { el } = this;
    const route = this.layer.buses.get(number)?.route ?? "Bus";
    this.open("bus", "BUS", route, `/api/map/bus/${encodeURIComponent(number)}`, (bus) => [
      el("p", { class: "bus-to", text: bus.destination ? `to ${bus.destination}` : "Destination unknown" }),
      bus.stops.length ? el("ol", { class: "bus-stops" }, ...bus.stops.map((stop, i) => el("li", {}, el("span", { text: stop.name }),
        el("strong", { text: stop.time ? whenAtStop(stop, bus.now) : i === 0 ? "next stop" : "" })))) : el("p", { class: "ev-small", text: "We don't know this bus's route today, so there are no next stops." }),
      bus.stops.length && !bus.times_ready ? el("p", { class: "ev-small", text: "Times follow in a moment." }) : null,
      el("p", { class: `ev-small${bus.position_age > 180 ? " stale" : ""}`, text: `Its position is ${ageText(bus.position_age)}. In between we estimate where it is.` }),
      this.ageLine(bus),
    ]);
    this.layer.picked = number; // after opening: that closed the previous panel and its pick
  }

  openStop(id, name) {
    const { el } = this;
    this.open("busstop", "BUS STOP", name, `/api/map/bus-stops/next?ids=${encodeURIComponent(id)}`, (answer) => {
      const stop = answer.stops[0];
      if (!stop) return [el("p", { class: "muted", text: "This stop isn't in the timetable any more." })];
      return [
        el("p", { class: "bus-routes" }, ...stop.routes.map((route) => this.badge(route))),
        stop.next.length ? el("ol", { class: "bus-stops" }, ...stop.next.map((bus) => el("li", {}, this.badge(bus.route), el("span", { text: bus.destination }), el("strong", { text: whenAtStop(bus, answer.now) }))))
          : el("p", { class: "ev-small", text: "No buses on their way to this stop right now." }),
        answer.times_ready || !stop.next.length ? null : el("p", { class: "ev-small", text: "Times follow in a moment." }),
        this.ageLine(answer),
      ];
    });
  }

  closed() {
    this.layer.picked = null;
  }
}
