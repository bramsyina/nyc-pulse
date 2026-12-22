// Citi Bike stations at street level, in our own glossy style.
//
// /api/bikes/stations (where each station is; once, and again when the list
// changes) + /api/bikes/status (bikes, e-bikes, docks for every station, in
// the same order; every minute, the feed's own pace) become one GeoJSON
// source. Zoomed out, hexagon areas appear only where bikes or docks are running out.
//
// Three looks (?look=bubbles|pins|glow): glossy bubbles (default), pins, or
// soft glowing pools of light. Colors are ours, never Citi Bike's.

export const BIKE_COLORS = {
  ok: "#0ea37c", // plenty: deep jade (aqua would vanish into the glass city)
  few: "#ffab2e", // a couple left: amber
  empty: "#ff4d6a", // no bikes: coral
  full: "#7c5cff", // no free docks: violet
  closed: "#a6afb8", // not renting or returning: calm grey, no glow
};
export const AREA_COLORS = { good: BIKE_COLORS.ok, low: BIKE_COLORS.few, dry: BIKE_COLORS.empty, full: BIKE_COLORS.full };
export const STATE_WORDS = {
  ok: "Bikes available",
  few: "Only a few bikes left",
  empty: "Empty: no bikes right now",
  full: "Full: no free docks",
  closed: "Out of service right now",
};
export const BIKE_CREDIT = "Bike data: Citi Bike system data (Lyft), used under its Data Sharing Policy. Not affiliated.";

const STYLE_LAYERS = {
  bubbles: ["st-bikes-bubble", "st-bikes-shine", "st-bikes-halo", "st-bikes-alert", "st-bikes-alert-shine", "st-bikes-count"],
  pins: ["st-bikes-pin"],
  glow: ["st-bikes-glow", "st-bikes-glow-core", "st-bikes-count"],
};
export const CLICKABLE_LAYERS = ["st-bikes-alert", "st-bikes-bubble", "st-bikes-pin", "st-bikes-glow-core"];
export const AREA_LAYER = "st-bike-areas";
const ALL_LAYERS = ["st-bike-areas", "st-bike-areas-line", ...new Set(Object.values(STYLE_LAYERS).flat())];

const STATE = ["get", "state"];
const COLOR = ["match", STATE, "ok", BIKE_COLORS.ok, "few", BIKE_COLORS.few, "empty", BIKE_COLORS.empty, "full", BIKE_COLORS.full, BIKE_COLORS.closed];
const CLOSED = ["==", STATE, "closed"];
const ALERT = ["match", STATE, ["empty", "full"], true, false]; // stations that should stand out
// In the middle zoom a normal station is only a small, soft dot: hundreds of bright
// bubbles would drown tonight's events. Close by (from CLOSE_BY) it's a full bubble again.
const CLOSE_BY = 16;
const COUNTS_FROM = 15.6; // the numbers appear once the bubbles are big enough for them

// Stations fade in as the hexagon areas fade out, just below street level's zoom.
const STATIONS_FROM = 13.6;
const STATIONS_FULL = 14.1; // street level opens closer than this: stations first

// Zoomed out, only areas where something is going on get a color: running dry
// (no bikes) or full (no docks). The others stay invisible but can still be tapped.
const AREA_ALERT = ["match", ["get", "level"], ["dry", "full"], true, false];
const areaOpacity = (value) => ["case", AREA_ALERT, value, 0];
const AREA_COLOR = ["match", ["get", "level"], "full", AREA_COLORS.full, AREA_COLORS.dry];

function stationsOpacity(value, stale) {
  const factor = stale ? 0.4 : 1;
  const scaled = typeof value === "number" ? value * factor : ["*", factor, value];
  return ["interpolate", ["linear"], ["zoom"], STATIONS_FROM, 0, STATIONS_FULL, scaled];
}

function byZoom(...stops) {
  return ["interpolate", ["linear"], ["zoom"], ...stops];
}

// --- pins: drawn once on a canvas, so no image files or data: URLs ------------------------

function pinImage(color, closed) {
  const scale = 2; // sharp on retina screens
  const width = 30;
  const height = 40;
  const canvas = document.createElement("canvas");
  canvas.width = width * scale;
  canvas.height = height * scale;
  const ctx = canvas.getContext("2d");
  ctx.scale(scale, scale);
  // The drop: a round head narrowing to a point at the bottom.
  ctx.beginPath();
  ctx.moveTo(15, 38);
  ctx.bezierCurveTo(11, 30, 3.5, 23, 3.5, 14);
  ctx.arc(15, 14, 11.5, Math.PI, 0);
  ctx.bezierCurveTo(26.5, 23, 19, 30, 15, 38);
  ctx.closePath();
  const fill = ctx.createLinearGradient(0, 2, 0, 30);
  fill.addColorStop(0, closed ? "#dfe3e7" : "#ffffff");
  fill.addColorStop(0.35, color);
  fill.addColorStop(1, color);
  ctx.fillStyle = fill;
  ctx.shadowColor = "rgba(10, 60, 80, 0.35)";
  ctx.shadowBlur = closed ? 0 : 3;
  ctx.shadowOffsetY = 1;
  ctx.fill();
  ctx.shadowColor = "transparent";
  ctx.lineWidth = 2;
  ctx.strokeStyle = "#ffffff";
  ctx.stroke();
  if (!closed) {
    // The glossy highlight on the head.
    ctx.beginPath();
    ctx.ellipse(12, 8.5, 6.5, 3.6, -0.35, 0, Math.PI * 2);
    ctx.fillStyle = "rgba(255, 255, 255, 0.7)";
    ctx.fill();
  }
  return { image: ctx.getImageData(0, 0, canvas.width, canvas.height), pixelRatio: scale };
}

// --- layers ---------------------------------------------------------------------------------

// A glossy bubble: the colored circle and its white shine. Closed stations are see-through grey, without a shine.
function bubble(id, shineId, filter, { radius, stroke, shine, opacity }) {
  return [
    {
      id, type: "circle", source: "bikes", filter,
      paint: {
        "circle-color": ["case", CLOSED, "rgba(166, 175, 184, 0.57)", COLOR],
        "circle-radius": radius,
        "circle-stroke-color": ["case", CLOSED, "rgba(221, 226, 230, 0.6)", "#ffffff"],
        "circle-stroke-width": stroke,
        "circle-opacity": opacity(0.96),
        "circle-stroke-opacity": opacity(1),
        "circle-pitch-alignment": "viewport",
      },
    },
    {
      id: shineId, type: "circle", source: "bikes", filter: ["all", filter, ["!", CLOSED]],
      paint: {
        "circle-color": "#ffffff",
        "circle-radius": shine,
        "circle-translate": byZoom(14, ["literal", [-1, -1.3]], 16, ["literal", [-2.6, -3]], 17.5, ["literal", [-4, -4.6]]),
        "circle-translate-anchor": "viewport",
        "circle-blur": 0.35,
        "circle-opacity": opacity(0.72),
        "circle-pitch-alignment": "viewport",
      },
    },
  ];
}

function layerDefinitions(stale) {
  const live = stale ? 0.4 : 1; // old data is drawn faint
  const text = {
    "text-field": ["to-string", ["get", "bikes"]],
    "text-font": ["Nunito ExtraBold"],
    "text-size": byZoom(COUNTS_FROM, 9.5, 17.5, 13),
    "text-allow-overlap": false,
    "text-pitch-alignment": "viewport",
  };
  return [
    {
      id: "st-bike-areas", type: "fill", source: "bike-areas", maxzoom: 14.2,
      paint: {
        "fill-color": AREA_COLOR,
        "fill-opacity": byZoom(11, areaOpacity(stale ? 0.12 : 0.36), STATIONS_FROM, areaOpacity(stale ? 0.1 : 0.3), STATIONS_FULL, 0),
      },
    },
    {
      id: "st-bike-areas-line", type: "line", source: "bike-areas", maxzoom: 14.2, filter: AREA_ALERT,
      paint: { "line-color": AREA_COLOR, "line-width": byZoom(11, 0.8, 14, 1.6), "line-opacity": byZoom(11, 0.5, STATIONS_FROM, 0.7, STATIONS_FULL, 0) },
    },
    // Bubbles. Normal and empty/full stations have their own layers, so each size depends on the
    // zoom alone. (One layer with "zoom and state" is sized per map tile, and in a tilted view
    // the tiles close to you are a zoom ahead: big bubbles among small dots.)
    ...bubble("st-bikes-bubble", "st-bikes-shine", ["!", ALERT], {
      radius: byZoom(14, 2.4, 15.2, 4.2, CLOSE_BY, 9.5, 17.5, 13.5),
      stroke: byZoom(14, 0.4, 15.2, 0.8, CLOSE_BY, 1.6, 17.5, 2),
      shine: byZoom(15.2, 0, CLOSE_BY, 3.5, 17.5, 5),
      opacity: (value) => ["interpolate", ["linear"], ["zoom"], STATIONS_FROM, 0, STATIONS_FULL, 0.6 * value * live, 15.2, 0.6 * value * live, CLOSE_BY, value * live],
    }),
    {
      id: "st-bikes-halo", type: "circle", source: "bikes", filter: ALERT,
      paint: {
        "circle-color": COLOR,
        "circle-radius": byZoom(14, 8, 16, 17, 17.5, 25),
        "circle-blur": 0.85,
        "circle-opacity": stationsOpacity(0.5, stale),
        "circle-pitch-alignment": "viewport",
      },
    },
    ...bubble("st-bikes-alert", "st-bikes-alert-shine", ALERT, {
      radius: byZoom(14, 5.5, 15.2, 8.5, CLOSE_BY, 11.5, 17.5, 16),
      stroke: byZoom(14, 1.6, 17.5, 3),
      shine: byZoom(14, 1.8, CLOSE_BY, 3.5, 17.5, 5),
      opacity: (value) => stationsOpacity(value, stale),
    }),
    // Pins.
    {
      id: "st-bikes-pin", type: "symbol", source: "bikes",
      layout: {
        "icon-image": ["concat", "bike-pin-", STATE],
        "icon-anchor": "bottom",
        "icon-size": byZoom(14, ["case", ALERT, 0.6, 0.3], 15.2, ["case", ALERT, 0.78, 0.42], CLOSE_BY, ["case", ALERT, 0.95, 0.8], 17.5, ["case", ALERT, 1.25, 1.05]),
        "icon-allow-overlap": true,
        "icon-pitch-alignment": "viewport",
        "symbol-sort-key": ["case", CLOSED, 0, ALERT, 2, 1],
        ...text,
        "text-field": ["step", ["zoom"], "", 15, ["to-string", ["get", "bikes"]]], // layout zooms count in whole steps
        "text-size": byZoom(15, 9, 17.5, 12),
        "text-anchor": "center",
        "text-offset": byZoom(15, ["literal", [0, -2.1]], 17.5, ["literal", [0, -2.2]]),
        "text-allow-overlap": true,
      },
      paint: {
        "icon-opacity": stationsOpacity(["case", CLOSED, 0.6, 1], stale),
        "text-color": "#ffffff",
        "text-halo-color": "rgba(0, 40, 55, 0.35)",
        "text-halo-width": 0.8,
        "text-opacity": stationsOpacity(1, stale),
      },
    },
    // Glow: pools of light on the ground, bigger with more bikes.
    {
      id: "st-bikes-glow", type: "circle", source: "bikes", filter: ["!", CLOSED],
      paint: {
        "circle-color": COLOR,
        "circle-radius": byZoom(
          14, ["*", 2.4, ["sqrt", ["+", 1, ["get", "bikes"]]]],
          16, ["*", 5.5, ["sqrt", ["+", 1, ["get", "bikes"]]]],
          17.5, ["*", 9, ["sqrt", ["+", 1, ["get", "bikes"]]]],
        ),
        "circle-blur": 1,
        "circle-opacity": stationsOpacity(["case", ALERT, 0.75, 0.55], stale),
        "circle-pitch-alignment": "map",
      },
    },
    {
      id: "st-bikes-glow-core", type: "circle", source: "bikes",
      paint: {
        "circle-color": ["case", CLOSED, BIKE_COLORS.closed, "#ffffff"],
        "circle-radius": byZoom(14, 1.8, 16, 3.6, 17.5, 5.5),
        "circle-stroke-color": COLOR,
        "circle-stroke-width": ["case", CLOSED, 0, 1.5],
        "circle-opacity": stationsOpacity(["case", CLOSED, 0.5, 0.95], stale),
        "circle-stroke-opacity": stationsOpacity(1, stale),
        "circle-pitch-alignment": "map",
      },
    },
    {
      id: "st-bikes-count", type: "symbol", source: "bikes", minzoom: COUNTS_FROM, filter: ["!", CLOSED],
      layout: text,
      paint: {
        "text-color": "#ffffff",
        "text-halo-color": "rgba(0, 40, 55, 0.45)",
        "text-halo-width": 1,
        "text-opacity": stationsOpacity(1, stale),
      },
    },
  ];
}

// --- the layer ------------------------------------------------------------------------------

export class Bikes {
  constructor(map, { getJSON, beforeLayer, onAge }) {
    this.map = map;
    this.getJSON = getJSON;
    this.onAge = onAge;
    this.stations = []; // [id, name, lon, lat, capacity, region]
    this.version = null;
    this.outlines = {};
    this.status = null;
    this.timer = null;
    this.active = false;
    this.stale = false;
    this.askedAt = 0;
    this.settings = { style: "bubbles", graphics: "high" };

    map.addSource("bikes", { type: "geojson", data: { type: "FeatureCollection", features: [] }, attribution: BIKE_CREDIT });
    map.addSource("bike-areas", { type: "geojson", data: { type: "FeatureCollection", features: [] } });
    for (const [state, color] of Object.entries(BIKE_COLORS)) {
      const { image, pixelRatio } = pinImage(color, state === "closed");
      map.addImage(`bike-pin-${state}`, image, { pixelRatio });
    }
    for (const layer of layerDefinitions(false)) map.addLayer({ ...layer, layout: { ...layer.layout, visibility: "none" } }, beforeLayer);
  }

  // Which layers show: only at street level, only the chosen look.
  configure({ world, style, graphics, visible = true }) {
    if (style) this.settings.style = style;
    if (graphics) this.settings.graphics = graphics;
    const street = world === "street" && visible; // switched off: nothing drawn, nothing fetched
    const wanted = new Set(street ? ["st-bike-areas", "st-bike-areas-line", ...STYLE_LAYERS[this.settings.style]] : []);
    if (this.settings.graphics === "low") wanted.delete("st-bikes-halo");
    for (const id of ALL_LAYERS) this.map.setLayoutProperty(id, "visibility", wanted.has(id) ? "visible" : "none");
    if (street && !this.active) {
      this.active = true;
      this.refresh();
    } else if (!street && this.active) {
      this.active = false;
      clearTimeout(this.timer);
    }
  }

  setStale(stale) {
    if (stale === this.stale) return;
    this.stale = stale;
    for (const layer of layerDefinitions(stale)) {
      for (const [property, value] of Object.entries(layer.paint)) {
        if (property.endsWith("opacity")) this.map.setPaintProperty(layer.id, property, value);
      }
    }
  }

  async loadStations() {
    const data = await this.getJSON("/api/bikes/stations");
    this.stations = data.stations;
    this.version = data.version;
    this.outlines = data.areas;
  }

  async refresh() {
    clearTimeout(this.timer);
    if (!this.active || document.hidden) return;
    let wait = 60;
    try {
      let status = await this.getJSON("/api/bikes/status");
      if (status.version !== this.version) {
        await this.loadStations();
        if (status.version !== this.version) status = await this.getJSON("/api/bikes/status");
      }
      this.status = status;
      wait = status.refresh_seconds || 60;
      this.draw();
      this.setStale(status.stale);
      this.onAge?.({ stale: status.stale, age: status.age_seconds });
    } catch (error) {
      this.onAge?.({ error: true, notReady: error.status === 503 });
    }
    if (this.active && !document.hidden) this.timer = setTimeout(() => this.refresh(), wait * 1000);
  }

  /** Every station in service with its numbers, for "bikes nearby" in an event's panel.
      Also works underground, where this layer sleeps: then it asks once, at most every minute. */
  async current() {
    if (!this.status || (!this.active && Date.now() - this.askedAt > 60_000)) {
      this.askedAt = Date.now();
      this.status = await this.getJSON("/api/bikes/status");
      if (this.status.version !== this.version) await this.loadStations();
    }
    const stations = [];
    this.status.stations.forEach((row, i) => {
      const station = this.stations[i];
      if (row && station && row[3] !== "closed") stations.push({ name: station[1], lon: station[2], lat: station[3], bikes: row[0], docks: row[2] });
    });
    return { stations, stale: this.status.stale };
  }

  resume() {
    if (this.active) this.refresh();
  }

  pause() {
    clearTimeout(this.timer);
  }

  draw() {
    const features = [];
    this.status.stations.forEach((row, i) => {
      const station = this.stations[i];
      if (!row || !station) return;
      const [bikes, ebikes, docks, state] = row;
      features.push({
        type: "Feature",
        id: i,
        properties: { i, bikes, ebikes, docks, state },
        geometry: { type: "Point", coordinates: [station[2], station[3]] },
      });
    });
    this.map.getSource("bikes").setData({ type: "FeatureCollection", features });
    const fields = this.status.area_fields;
    const areas = this.status.areas.map((row) => {
      const area = Object.fromEntries(fields.map((field, k) => [field, row[k]]));
      return { type: "Feature", properties: area, geometry: { type: "Polygon", coordinates: [this.outlines[area.area] ?? []] } };
    }).filter((feature) => feature.geometry.coordinates[0].length);
    this.map.getSource("bike-areas").setData({ type: "FeatureCollection", features: areas });
  }

  // The station shown at feature index i: [id, name, lon, lat, capacity, region].
  station(i) {
    return this.stations[i] ?? null;
  }
}
