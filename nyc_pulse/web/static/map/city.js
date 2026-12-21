// Our own city at street level: every NYC building from the city's open data,
// painted by era and type, and a soft tree canopy.
//
// The tiles come from our server (nyc_pulse/city/build.py, served at /tiles/).
// They carry their own level of detail: city blocks as simple massing up to
// zoom 13, every real building from zoom 14. To avoid a jump at zoom 14 the
// map reads the same tiles twice: "city" stops at zoom 13 (its massing is
// enlarged as you zoom in), "city-detail" starts at 14, and the two building
// layers change over between zoom 14 and 14.4 (one of them is always solid, so
// the city never looks washed out).
//
// Buildings carry h (height in meters) and s (style, see STYLES below and
// nyc_pulse/city/classify.py). Trees carry s (size 0-3); at zoom 15 also k (kind),
// g (green) and f (a park filler tree), for the 3D trees (forest.js).

import { ForestLayer, TREES_FROM_ZOOM } from "./forest.js";

export const CITY_CREDIT =
  "Buildings and trees: NYC Open Data (OTI, City Planning, NYC Parks) · New Jersey buildings: © OpenStreetMap contributors";

// The same order as STYLES in nyc_pulse/city/classify.py.
export const STYLES = ["home", "brownstone", "brick", "castiron", "deco", "glass", "modern", "industrial", "civic", "small", "plain"];

// Three palettes (?look=era|soft|white). Colors are ours: fresh and bright,
// not photographs. Glass towers get lighter and more teal as they rise.
const PALETTES = {
  era: {
    home: "#ffd8b5", brownstone: "#c97a55", brick: "#ec8a6a", castiron: "#f6e7c6", deco: "#f0d89e",
    glass: ["#a9ecf5", "#2fbfdc"], modern: "#f8fcfc", industrial: "#a8c9b8", civic: "#ffd166",
    small: "#e6ece9", plain: "#e8eef2",
  },
  soft: {
    home: "#ffe9d6", brownstone: "#e6b39b", brick: "#f6c0ad", castiron: "#faf1dc", deco: "#f7e8c4",
    glass: ["#d2f4f8", "#86dceb"], modern: "#fbfdfd", industrial: "#cfe2d8", civic: "#ffe3a1",
    small: "#eef2f0", plain: "#f0f4f6",
  },
  white: {
    home: "#fbfcfc", brownstone: "#f3dccf", brick: "#f8e6df", castiron: "#fbf8ef", deco: "#faf3e2",
    glass: ["#c9f1f7", "#6fd5e8"], modern: "#ffffff", industrial: "#eef3f0", civic: "#ffdf8a",
    small: "#f7f9f8", plain: "#f6f8f9",
  },
};
export const BUILDING_LOOKS = Object.keys(PALETTES);

const TREE_GREENS = ["#4cc25a", "#2fa94e", "#7fd65f"];
const DETAIL_FULL = 14.2; // the real buildings are solid from here
const MASS_UNTIL = 14.4; // and only then does the massing under them fade out

function colorExpression(look) {
  const palette = PALETTES[look];
  const cases = [];
  STYLES.forEach((name, number) => {
    const color = palette[name];
    cases.push(number, Array.isArray(color)
      ? ["interpolate", ["linear"], ["get", "h"], 40, color[0], 300, color[1]]
      : color);
  });
  return ["match", ["get", "s"], ...cases, palette.modern];
}

// Screen pixels per meter on the ground at zoom 0, at New York's latitude
// (the map is 512 pixels wide at zoom 0; the earth is 30,381 km around there).
const PIXELS_PER_METER_Z0 = 512 / 30_381_000;
const pixels = (meters, zoom) => meters * PIXELS_PER_METER_Z0 * 2 ** zoom;
const TREE_SIZE = ["match", ["get", "s"], 0, 0.75, 1, 0.9, 2, 1.1, 1.3];

// Low graphics draws fewer trees at once (MAX_TREES in forest.js). In park woods ("f") it
// could run out, so there the canopy stays under them: never a bald patch.
function nearCanopyOpacity(graphics) {
  const drawnIn3D = graphics === "low" ? ["all", ["has", "k"], ["!", ["has", "f"]]] : ["has", "k"];
  return ["interpolate", ["linear"], ["zoom"], 14, 0, 14.5, 0.75,
    TREES_FROM_ZOOM, 0.75, TREES_FROM_ZOOM + 0.5, ["case", drawnIn3D, 0, 0.7]];
}

export class City {
  constructor(map, { getJSON, buildingsBefore, canopyBefore, treesBefore }) {
    this.treesBefore = treesBefore;
    this.map = map;
    this.getJSON = getJSON;
    this.buildingsBefore = buildingsBefore;
    this.canopyBefore = canopyBefore;
    this.ready = false;
    this.settings = { world: "underground", look: "era", graphics: "high", buildings: true, trees: true };
  }

  /** Ask which tile set is live and add the sources and layers. False if there are none yet. */
  async load() {
    let info;
    try {
      info = await this.getJSON("/api/map/city");
    } catch {
      return false; // no city tiles: the map keeps OpenFreeMap's buildings
    }
    const map = this.map;
    const common = { type: "vector", tiles: info.tiles, bounds: info.bounds, attribution: CITY_CREDIT };
    map.addSource("city", { ...common, minzoom: info.minzoom, maxzoom: 13 });
    map.addSource("city-detail", { ...common, minzoom: 14, maxzoom: info.maxzoom });
    const hidden = { visibility: "none" };
    const before = this.buildingsBefore;
    const extrusion = (id, source, minzoom, maxzoom, opacity) => map.addLayer({
      id, type: "fill-extrusion", source, "source-layer": "buildings", minzoom, maxzoom, layout: hidden,
      paint: {
        "fill-extrusion-color": colorExpression("era"),
        "fill-extrusion-height": ["get", "h"],
        "fill-extrusion-base": 0,
        "fill-extrusion-opacity": opacity,
        "fill-extrusion-vertical-gradient": true,
      },
    }, before);
    extrusion("st-city-mass", "city", 0, MASS_UNTIL, ["interpolate", ["linear"], ["zoom"], DETAIL_FULL, 1, MASS_UNTIL, 0]);
    extrusion("st-city-buildings", "city-detail", 14, 24, ["interpolate", ["linear"], ["zoom"], 14, 0, DETAIL_FULL, 1]);

    // The canopy: soft, overlapping pools of green that merge zoomed out.
    const canopy = (id, source, minzoom, maxzoom, fade) => map.addLayer({
      id, type: "circle", source, "source-layer": "trees", minzoom, maxzoom, layout: hidden,
      paint: {
        "circle-pitch-alignment": "map",
        "circle-pitch-scale": "map",
        // Zoomed out each dot stands for its whole grid cell (CANOPY_CELL in tiles.py halves
        // with every zoom as the map doubles), so it stays a few pixels wide; at zoom 15 it's
        // a real crown, 5 m across. (Zoom may only drive the outermost interpolate.)
        "circle-radius": ["interpolate", ["exponential", 2], ["zoom"],
          12, ["*", TREE_SIZE, 2.4], 13, ["*", TREE_SIZE, 2.8], 14, ["*", TREE_SIZE, 3.2],
          15, ["*", TREE_SIZE, pixels(5, 15)], 18, ["*", TREE_SIZE, pixels(5, 18)]],
        "circle-color": TREE_GREENS[1],
        "circle-blur": 0.55,
        "circle-opacity": fade,
      },
    }, this.canopyBefore); // under the subway lines, so they stay easy to follow
    canopy("st-city-canopy", "city", 12, 14.5, ["interpolate", ["linear"], ["zoom"], 12, 0, 12.6, 0.7, 14, 0.7, 14.5, 0]);
    // Up close the soft canopy hands over to the 3D trees as they grow (forest.js). In a
    // tilted view the far part of the map comes from zoom-14 tiles (their trees have no
    // "k"): there the canopy stays, under the small far-away trees.
    canopy("st-city-canopy-near", "city-detail", 14, 24, nearCanopyOpacity("high"));
    this.forest = new ForestLayer();
    map.addLayer(this.forest, this.treesBefore); // after the buildings, so they can hide trees behind them
    this.ready = true;
    this.apply();
    return true;
  }

  configure(settings) {
    Object.assign(this.settings, settings);
    this.apply();
  }

  apply() {
    if (!this.ready) return;
    const { world, look, graphics, buildings, trees } = this.settings;
    const street = world === "street";
    const set = (id, on) => this.map.setLayoutProperty(id, "visibility", on ? "visible" : "none");
    set("st-city-mass", street && buildings);
    set("st-city-buildings", street && buildings);
    set("st-city-canopy", street && trees);
    set("st-city-canopy-near", street && trees);
    this.forest.configure({ visible: street && trees, graphics });
    this.map.setPaintProperty("st-city-canopy-near", "circle-opacity", nearCanopyOpacity(graphics));
    const color = colorExpression(PALETTES[look] ? look : "era");
    this.map.setPaintProperty("st-city-mass", "fill-extrusion-color", color);
    this.map.setPaintProperty("st-city-buildings", "fill-extrusion-color", color);
    // Low graphics: no gradient on the walls (a little cheaper to draw).
    for (const id of ["st-city-mass", "st-city-buildings"]) {
      this.map.setPaintProperty(id, "fill-extrusion-vertical-gradient", graphics !== "low");
    }
  }
}
