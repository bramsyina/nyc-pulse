// Little glossy trees at street level, where the city's trees really stand.
//
// From zoom 15 the city tiles (city.js) carry every tree: street trees from
// NYC Parks' tree list and "filler" trees in park woods (from the city's
// LiDAR canopy). This layer reads them from the loaded tiles and draws each as
// a small sprite: a trunk and a shiny crown in one of four shapes (round,
// tall, cone, small flowering) and three greens, lit from the top left.
// Buildings in front hide the trees behind them (we share the map's depth).
//
// GFX Low: only the near trees and at most 30,000; the soft canopy shows the rest.

import { compile, mercatorX, mercatorY, ORIGIN } from "./trains.js";

export const TREES_FROM_ZOOM = 14.8; // they grow out of the soft canopy between here and +0.5
const MAX_TREES = { high: 60_000, low: 30_000 };
// The list is read in rounds, near to far, so that the limit above only ever costs the
// farthest trees. Round 0: every tree from the zoom-15 tiles around the camera. Then the
// trees from the smaller zooms, up to these distances (meters) from the middle of the view.
const FAR_ROUNDS_M = [3_000, 6_000, 12_000];
const CROWN_M = [5, 7, 10, 13]; // crown width (meters) per size class
const FLOATS = 6; // pos 2, size, kind, green, seed

// Crown colors, red/green/blue from 0 to 1. Blossom has its own pinks: mixing
// pink into a green gives grey (they cancel out), which is what we had first.
export const GREENS = [[0.30, 0.76, 0.35], [0.18, 0.63, 0.31], [0.50, 0.84, 0.37]];
export const BLOSSOMS = [[1.00, 0.62, 0.79], [0.98, 0.52, 0.72], [1.00, 0.74, 0.86]];
const glsl = (colors) => `vec3[3](${colors.map((c) => `vec3(${c.map((v) => v.toFixed(3)).join(", ")})`).join(", ")})`;

const VERTEX = `#version 300 es
uniform mat4 u_matrix;
uniform float u_px_per_m;     // device pixels per meter at the middle of the screen
uniform float u_center_w;
uniform float u_grow;         // 0..1: trees grow out of the canopy as you zoom in
uniform vec2 u_viewport;      // half the drawing buffer
in vec2 a_pos;
in float a_size;
in float a_kind;
in float a_green;
in float a_seed;
out float v_kind;
out float v_green;
out float v_seed;
void main() {
  vec4 base = u_matrix * vec4(a_pos, 0.0, 1.0);
  float meters = a_size;
  float px = meters * u_px_per_m * clamp(u_center_w / base.w, 0.25, 2.5) * u_grow;
  gl_PointSize = min(px * 1.25, 255.0);
  // The sprite stands on its base point: move its middle up by half its height.
  gl_Position = base + vec4(0.0, gl_PointSize * 0.5 / u_viewport.y * base.w, 0.0, 0.0);
  v_kind = a_kind;
  v_green = a_green;
  v_seed = a_seed;
}`;

const FRAGMENT = `#version 300 es
precision mediump float;
uniform float u_gloss;
in float v_kind;
in float v_green;
in float v_seed;
out vec4 fragColor;
void main() {
  vec2 p = gl_PointCoord * 2.0 - 1.0;
  p.y = -p.y;                               // up is up
  int kind = int(v_kind + 0.5);
  // Crown: round (0), tall (1), cone (2), small flowering (3).
  vec2 c = vec2(0.0, 0.18);
  vec2 r = kind == 1 ? vec2(0.5, 0.8) : kind == 3 ? vec2(0.62, 0.55) : vec2(0.78, 0.72);
  float crown;
  vec2 q = (p - c) / r;
  if (kind == 2) {
    // A cone: narrow at the top, a rounded base.
    float y = (p.y + 0.45) / 1.35;          // 0 at the bottom, 1 at the tip
    float half_width = 0.72 * (1.0 - y);
    crown = (y >= 0.0 && y <= 1.0 && abs(p.x) <= half_width) ? 1.0 : 0.0;
    q = vec2(p.x / max(half_width, 0.05), y * 2.0 - 1.0);
  } else {
    crown = step(dot(q, q), 1.0);
  }
  float trunk = step(abs(p.x), 0.09) * step(p.y, -0.3) * step(-0.98, p.y);
  if (crown < 0.5 && trunk < 0.5) discard;

  vec3 greens[3] = ${glsl(GREENS)};
  vec3 blossoms[3] = ${glsl(BLOSSOMS)};
  int shade = int(v_green + 0.5);
  bool blossom = kind == 3 && fract(v_seed * 7.0) > 0.45; // about half of the flowering kinds
  vec3 leaf = blossom ? blossoms[shade] : greens[shade];
  vec3 color;
  if (crown > 0.5) {
    // Lit from the top left, darker underneath, with a glossy highlight.
    float light = clamp(0.62 - 0.38 * q.x + 0.42 * q.y, 0.25, 1.1);
    color = leaf * light;
    float spot = exp(-dot(q - vec2(-0.38, 0.42), q - vec2(-0.38, 0.42)) * 9.0);
    color += vec3(u_gloss * spot);
  } else {
    color = vec3(0.55, 0.38, 0.25);
  }
  fragColor = vec4(min(color, vec3(1.0)), 1.0);
}`;

const READ_MS_PER_FRAME = 4;
const READ_AGAIN_MS = 400; // while tiles stream in, at most this often

export class ForestLayer {
  constructor() {
    this.id = "city-trees-3d";
    this.type = "custom";
    this.renderingMode = "3d"; // shares the depth buffer: buildings hide what's behind them
    this.options = { visible: false, graphics: "high" };
    this.data = new Float32Array(0);
    this.count = 0;
    this.dirty = true; // new tiles or settings: read the trees again
    this.reading = null; // the reading in progress, spread over frames
    this.lastRead = -Infinity;
    this.timer = null;
  }

  configure(options) {
    Object.assign(this.options, options);
    this.dirty = true;
    this.map?.triggerRepaint();
  }

  onAdd(map, gl) {
    this.map = map;
    const program = gl.createProgram();
    gl.attachShader(program, compile(gl, gl.VERTEX_SHADER, VERTEX));
    gl.attachShader(program, compile(gl, gl.FRAGMENT_SHADER, FRAGMENT));
    gl.linkProgram(program);
    if (!gl.getProgramParameter(program, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(program));
    this.program = program;
    this.buffer = gl.createBuffer();
    this.vao = gl.createVertexArray();
    gl.bindVertexArray(this.vao);
    gl.bindBuffer(gl.ARRAY_BUFFER, this.buffer);
    for (const [name, size, offset] of [["a_pos", 2, 0], ["a_size", 1, 2], ["a_kind", 1, 3], ["a_green", 1, 4], ["a_seed", 1, 5]]) {
      const location = gl.getAttribLocation(program, name);
      gl.enableVertexAttribArray(location);
      gl.vertexAttribPointer(location, size, gl.FLOAT, false, FLOATS * 4, offset * 4);
    }
    gl.bindVertexArray(null);
    this.uniforms = Object.fromEntries(["u_matrix", "u_px_per_m", "u_center_w", "u_grow", "u_viewport", "u_gloss"]
      .map((name) => [name, gl.getUniformLocation(program, name)]));
    // New tiles or a new view: read the trees again.
    const later = () => {
      this.dirty = true;
      clearTimeout(this.timer);
      this.timer = setTimeout(() => map.triggerRepaint(), 250);
    };
    this.onSourceData = (event) => { if (event.sourceId === "city" && event.tile) later(); };
    map.on("sourcedata", this.onSourceData);
    map.on("moveend", later);
    this.onMoveEnd = later;
  }

  onRemove(map, gl) {
    map.off("sourcedata", this.onSourceData);
    map.off("moveend", this.onMoveEnd);
    gl.deleteProgram(this.program);
    gl.deleteBuffer(this.buffer);
    gl.deleteVertexArray(this.vao);
  }

  /**
   * Read the trees from the loaded tiles. Near the camera those are zoom-15 tiles with
   * every tree and its kind; far away in a tilted view they're smaller zooms with fewer
   * trees and no kind, so there each gets a shape and green from its place. (Low
   * graphics leaves the far ones to the soft canopy, city.js.)
   *
   * A tilted view over Central Park has 60,000 trees. Reading them in one go would
   * freeze the map for a moment, so each frame does a few milliseconds of it; the old
   * trees stay until the new list is complete.
   */
  startReading() {
    this.dirty = false;
    this.lastRead = performance.now();
    const low = this.options.graphics === "low";
    const features = this.map.querySourceFeatures("city", { sourceLayer: "trees" });
    const max = MAX_TREES[low ? "low" : "high"];
    this.reading = { features, at: 0, low, round: 0, center: this.map.getCenter(), max, seen: new Set(), count: 0,
      data: new Float32Array(Math.min(features.length, max) * FLOATS) };
  }

  /** Read on for a few milliseconds. */
  readSome() {
    const job = this.reading;
    const stopAt = performance.now() + READ_MS_PER_FRAME;
    let done = 0;
    while (job.count < job.max) {
      if (job.at === job.features.length) {
        if (job.low || job.round === FAR_ROUNDS_M.length) break;
        job.round += 1;
        job.at = 0;
      }
      if (!job.features.length) break; // no trees here at all
      if (++done % 256 === 0 && performance.now() > stopAt) return; // go on in the next frame
      const feature = job.features[job.at++];
      const p = feature.properties;
      const far = p.k === undefined;
      if (far !== job.round > 0) continue;
      const [lon, lat] = feature.geometry.coordinates;
      if (far) {
        const meters = Math.hypot((lon - job.center.lng) * 84_300, (lat - job.center.lat) * 111_000);
        if (meters > FAR_ROUNDS_M[job.round - 1] || meters <= (FAR_ROUNDS_M[job.round - 2] ?? -1)) continue;
      }
      const key = Math.round((lon + 75) * 1e6) * 2 ** 26 + Math.round((lat - 40) * 1e6);
      if (job.seen.has(key)) continue; // a tree can come back from more than one tile copy
      job.seen.add(key);
      const seed = (Math.abs(lon * 1e5 + lat * 1e5) % 1000) / 1000; // the same on every visit
      const n = job.count++ * FLOATS;
      job.data[n] = mercatorX(lon) - ORIGIN[0];
      job.data[n + 1] = mercatorY(lat) - ORIGIN[1];
      job.data[n + 2] = CROWN_M[p.s] ?? 7;
      job.data[n + 3] = far ? (seed < 0.75 ? 0 : 1) : p.k;
      job.data[n + 4] = far ? Math.floor(seed * 97) % 3 : p.g ?? 0;
      job.data[n + 5] = seed;
    }
    this.data = job.data;
    this.count = job.count;
    this.uploaded = false;
    this.reading = null;
  }

  render(gl, options) {
    const zoom = this.map.getZoom();
    if (!this.options.visible || zoom < TREES_FROM_ZOOM) return;
    if (this.dirty && !this.reading && performance.now() - this.lastRead > READ_AGAIN_MS) this.startReading();
    if (this.reading) this.readSome();
    if (this.reading || this.dirty) this.map.triggerRepaint(); // more to do in the next frame
    if (!this.count) return;
    const m = options.defaultProjectionData.mainMatrix;
    const matrix = Float32Array.from(m);
    for (let i = 0; i < 4; i++) matrix[12 + i] = m[12 + i] + ORIGIN[0] * m[i] + ORIGIN[1] * m[4 + i];
    const center = this.map.getCenter();
    const cx = mercatorX(center.lng) - ORIGIN[0];
    const cy = mercatorY(center.lat) - ORIGIN[1];
    const pixelRatio = gl.drawingBufferWidth / this.map.getCanvas().clientWidth;
    const metersPerUnit = 40_075_016.7 * Math.cos((center.lat * Math.PI) / 180);

    gl.useProgram(this.program);
    gl.uniformMatrix4fv(this.uniforms.u_matrix, false, matrix);
    gl.uniform1f(this.uniforms.u_px_per_m, (512 * 2 ** zoom * pixelRatio) / metersPerUnit);
    gl.uniform1f(this.uniforms.u_center_w, matrix[3] * cx + matrix[7] * cy + matrix[15]);
    gl.uniform1f(this.uniforms.u_grow, Math.min(1, (zoom - TREES_FROM_ZOOM) / 0.5));
    gl.uniform2f(this.uniforms.u_viewport, gl.drawingBufferWidth / 2, gl.drawingBufferHeight / 2);
    gl.uniform1f(this.uniforms.u_gloss, this.options.graphics === "low" ? 0.12 : 0.42);
    gl.bindVertexArray(this.vao);
    gl.bindBuffer(gl.ARRAY_BUFFER, this.buffer);
    if (!this.uploaded) {
      gl.bufferData(gl.ARRAY_BUFFER, this.data.subarray(0, this.count * FLOATS), gl.STATIC_DRAW);
      this.uploaded = true;
    }
    gl.enable(gl.DEPTH_TEST);
    gl.depthFunc(gl.LEQUAL);
    gl.depthMask(true);
    gl.disable(gl.BLEND); // crisp, solid sprites: no sorting needed
    gl.drawArrays(gl.POINTS, 0, this.count);
    gl.bindVertexArray(null);
  }
}
