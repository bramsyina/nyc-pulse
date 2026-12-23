// Small buses, drawn by our own WebGL layer: one little 3D model, drawn once per bus.
//
// Three looks (?look=toy|paper|streak):
//   toy     a glossy toy bus: rounded, cream roof, indigo body (default)
//   paper   a flat paper cut-out lying on the street
//   streak  no bus at all, only a streak of light
//
// The model and its colors are ours, not the MTA's. All buses share one size per zoom level:
// bigger than real when you're far away, close to real size when you're near. Buildings hide
// the buses behind them, but a faint shape stays visible, so you can still follow a street.

import { compile, mercatorX, mercatorY, ORIGIN } from "./trains.js";
import { BusMotion, Road, solidity } from "./busmotion.js";

export const BUSES_FROM_ZOOM = 13.3;
const FADE_SECONDS = 0.8; // appearing, and leaving when a bus drops out of the data
const FLOATS = 8; // pos 2, direction 2, solidity, picked, moving, seed
const METERS_PER_UNIT = 40_075_016.7 * Math.cos((40.73 * Math.PI) / 180);
const SHAPES = { toy: [1, 0.34, 0.4], paper: [1, 0.42, 0.05], streak: [1, 0.3, 0.02] }; // length, width, height
const STYLE_NUMBER = { toy: 0, paper: 1, streak: 2 };
const LENGTH_PX = [[13.3, 6], [14, 10], [15, 18], [16, 28], [17.5, 54]]; // bus length on screen per zoom

function lengthPixels(zoom) {
  if (zoom <= LENGTH_PX[0][0]) return LENGTH_PX[0][1];
  for (let i = 1; i < LENGTH_PX.length; i++) {
    const [z0, p0] = LENGTH_PX[i - 1];
    const [z1, p1] = LENGTH_PX[i];
    if (zoom <= z1) return p0 + ((p1 - p0) * (zoom - z0)) / (z1 - z0);
  }
  return LENGTH_PX[LENGTH_PX.length - 1][1];
}

/** A box with rounded edges, 1 long: triangles of [x, y, z, normal x, y, z]. */
function roundedBox([length, width, height], radius) {
  const half = [length / 2, width / 2, height / 2];
  const r = Math.min(radius, ...half);
  const lines = half.map((h) => [-h, -h + r * 0.35, -h + r, h - r, h - r * 0.35, h]);
  const vertices = [];
  const corner = (axis, side, u, v) => {
    const p = [0, 0, 0];
    p[axis] = side * half[axis];
    p[(axis + 1) % 3] = lines[(axis + 1) % 3][u];
    p[(axis + 2) % 3] = lines[(axis + 2) % 3][v];
    const inner = p.map((value, i) => Math.max(-(half[i] - r), Math.min(half[i] - r, value)));
    const out = p.map((value, i) => value - inner[i]);
    const size = Math.hypot(...out) || 1;
    const normal = out.map((value) => value / size);
    return [...inner.map((value, i) => value + normal[i] * r), ...normal];
  };
  for (let axis = 0; axis < 3; axis++) {
    for (const side of [-1, 1]) {
      for (let u = 0; u < 5; u++) {
        for (let v = 0; v < 5; v++) {
          const [a, b, c, d] = [corner(axis, side, u, v), corner(axis, side, u + 1, v), corner(axis, side, u + 1, v + 1), corner(axis, side, u, v + 1)];
          vertices.push(...a, ...b, ...c, ...a, ...c, ...d);
        }
      }
    }
  }
  for (let i = 2; i < vertices.length; i += 6) vertices[i] += height / 2; // stand on the street
  return new Float32Array(vertices);
}

// The flat square under a bus: its shadow, the ring around the one you tapped, or the streak.
const SQUARE = new Float32Array([-1, -1, 1, -1, 1, 1, -1, -1, 1, 1, -1, 1].flatMap((v, i, all) => (i % 2 ? [] : [v, all[i + 1], 0, 0, 0, 1])));

const VERTEX = `#version 300 es
uniform mat4 u_matrix;
uniform float u_size;    // bus length in map units
uniform float u_lift;    // one meter in map units
uniform vec3 u_shape;    // length, width, height
uniform bool u_ground;   // drawing the flat square instead of the bus
uniform float u_reach;   // how far that square goes, in bus lengths
in vec3 a_local;
in vec3 a_normal;
in vec2 a_pos;
in vec2 a_dir;
in float a_solid;
in float a_picked;
in float a_moving;
in float a_seed;
out vec3 v_local;
out vec3 v_normal;
out float v_solid;
out float v_picked;
out float v_moving;
void main() {
  vec2 right = vec2(-a_dir.y, a_dir.x);               // y runs south on the map
  float side = u_shape.y * 0.75;                      // New York drives on the right
  float bump = 1.0 + 0.12 * a_picked;
  vec3 p = a_local * bump;
  if (u_ground) p.xy *= u_reach;
  vec2 flat_pos = a_dir * p.x + right * (p.y + side);
  vec3 world = vec3(a_pos + flat_pos * u_size, p.z * u_size + (u_ground ? 0.3 : 0.6) * u_lift);
  gl_Position = u_matrix * vec4(world, 1.0);
  v_local = vec3(a_local.x / u_shape.x * 2.0, a_local.y / u_shape.y * 2.0, a_local.z / u_shape.z);
  if (u_ground) v_local = a_local;
  v_normal = vec3(a_dir * a_normal.x + right * a_normal.y, a_normal.z);
  v_solid = a_solid;
  v_picked = a_picked;
  v_moving = a_moving;
}`;

const FRAGMENT = `#version 300 es
precision mediump float;
uniform bool u_ground;
uniform bool u_ghost;    // the part hidden behind a building
uniform int u_style;
uniform vec3 u_eye;      // toward the camera
uniform float u_detail;  // 0 far away (plain colors) .. 1 close by (windows, wheels, lights)
uniform float u_fade;
in vec3 v_local;
in vec3 v_normal;
in float v_solid;
in float v_picked;
in float v_moving;
out vec4 fragColor;

const vec3 BODY = vec3(0.396, 0.318, 0.898);   // indigo
const vec3 ROOF = vec3(1.000, 0.957, 0.867);   // cream
const vec3 GLASS = vec3(0.180, 0.235, 0.420);
const vec3 LAMP = vec3(1.000, 0.878, 0.478);

float band(float value, float from, float to, float soft) {
  return smoothstep(from - soft, from + soft, value) * (1.0 - smoothstep(to - soft, to + soft, value));
}

vec3 paint(vec3 p, vec3 n) {
  float up = abs(n.z), side = 1.0;
  bool front = p.x > 0.93, back = p.x < -0.93;
  float soft = mix(0.12, 0.03, u_detail);
  vec3 color = mix(BODY, ROOF, smoothstep(0.84 - soft, 0.84 + soft, p.z));
  float glass = band(p.z, 0.52, 0.76, soft);
  float posts = front || back ? 1.0 : mix(0.75, step(0.16, fract(p.x * 3.4 + 0.08)), u_detail);
  color = mix(color, GLASS, glass * posts * (front ? 1.0 : 0.92));
  color = mix(color, ROOF, u_detail * band(p.z, 0.40, 0.45, 0.015));            // a cream line around it
  if (!front && !back) {
    float wheel = min(length(vec2((abs(p.x) - 0.58) * 1.25, p.z * 1.0 - 0.04)), 9.0);
    color = mix(color, vec3(0.13, 0.13, 0.17), u_detail * (1.0 - smoothstep(0.17, 0.2, wheel)));
  }
  if ((front || back) && p.z < 0.3 && p.z > 0.14 && abs(p.y) > 0.45) color = mix(color, front ? LAMP : vec3(0.95, 0.25, 0.25), u_detail);
  return color;
}

void main() {
  float alpha = v_solid * u_fade;
  if (alpha < 0.01) discard;
  if (u_ground) {
    float d;
    vec4 color;
    if (u_style == 2) {
      // The streak: a bright head, and a tail that gets longer when the bus moves.
      float tail = mix(0.25, 0.95, v_moving);
      float x = v_local.x - 0.55;
      float across = v_local.y * 4.2;
      float body = x > 0.0 ? exp(-x * x * 90.0) : exp(x * 2.6 / tail);
      float width = x > 0.0 ? 1.0 : mix(1.0, 0.35, clamp(-x / 1.5, 0.0, 1.0));
      float light = body * exp(-across * across / (width * width));
      float core = exp(-(x * x * 60.0 + across * across * 2.6));
      color = vec4(mix(vec3(0.42, 0.24, 0.92), vec3(1.0, 0.97, 0.86), core), clamp(light * 0.85 + core, 0.0, 1.0));
      if (v_picked > 0.5) color.a = min(1.0, color.a * 1.6);
    } else {
      d = length(max(abs(v_local.xy) - vec2(0.42, 0.10), 0.0));
      color = vec4(0.06, 0.10, 0.22, 0.42 * (1.0 - smoothstep(0.0, 0.24, d)));
      if (v_picked > 0.5) {
        float ring = 1.0 - smoothstep(0.03, 0.07, abs(length(v_local.xy) - 0.86));
        color = mix(color, vec4(1.0, 0.75, 0.2, 1.0), ring);
      }
    }
    color.a *= alpha;
    if (u_ghost || color.a < 0.004) discard;
    fragColor = vec4(color.rgb * color.a, color.a);
    return;
  }
  vec3 n = normalize(v_normal);
  if (u_ghost) {
    float a = 0.16 * alpha;
    fragColor = vec4(mix(BODY, vec3(1.0), 0.25) * a, a);
    return;
  }
  vec3 color;
  if (u_style == 1) {
    // Paper: seen from above, white with an indigo edge, windows and a front.
    vec2 q = abs(v_local.xy);
    float edge = max(smoothstep(0.86, 0.9, q.x), smoothstep(0.66, 0.74, q.y));
    color = mix(vec3(0.995, 0.985, 0.96), BODY, edge);
    color = mix(color, vec3(0.70, 0.80, 0.93), u_detail * band(v_local.x, 0.52, 0.76, 0.03) * (1.0 - smoothstep(0.5, 0.56, q.y)));
    color = mix(color, vec3(0.87, 0.86, 0.95), u_detail * band(v_local.x, -0.62, 0.36, 0.03) * band(v_local.y, -0.3, 0.3, 0.05));
    color *= n.z > 0.5 ? 1.0 : 0.82;
  } else {
    color = paint(v_local, n);
    vec3 sun = normalize(vec3(-0.45, 0.42, 0.79));    // east, south, up: from the south-west
    float light = 0.80 + 0.28 * max(dot(n, sun), 0.0) + 0.04 * n.z;
    vec3 halfway = normalize(sun + u_eye);
    float shine = pow(max(dot(n, halfway), 0.0), 38.0) * 0.75 + pow(1.0 - max(dot(n, u_eye), 0.0), 4.0) * 0.18;
    color = color * light + vec3(shine);
  }
  if (v_picked > 0.5) color = mix(color, vec3(1.0, 0.82, 0.36), 0.16);
  fragColor = vec4(min(color, vec3(1.0)) * alpha, alpha);
}`;

export class BusLayer {
  constructor() {
    this.id = "live-buses";
    this.type = "custom";
    this.renderingMode = "3d"; // shares the depth buffer with the buildings
    this.options = { visible: false, style: "toy", graphics: "high" };
    this.buses = new Map(); // number -> {route, motion, road, at, ...}
    this.picked = null;
    this.data = new Float32Array(0);
    this.lastFrame = null;
    this.clockOffset = 0;
  }

  configure(options) {
    Object.assign(this.options, options);
    this.map?.triggerRepaint();
  }

  get animating() {
    return this.options.visible && this.buses.size > 0 && this.map?.getZoom() >= BUSES_FROM_ZOOM;
  }

  /** rows: the buses of every loaded square; now: the server's clock. */
  update(rows, now) {
    const device = Date.now() / 1000;
    this.clockOffset = Math.abs(now - device) > 90 ? now - device : 0; // only when this device's clock is clearly off
    const frame = performance.now() / 1000;
    const seen = new Set();
    for (const row of rows) {
      seen.add(row.bus);
      let bus = this.buses.get(row.bus);
      if (!bus) {
        bus = { motion: new BusMotion(), born: frame, gone: null, dir: null };
        this.buses.set(row.bus, bus);
      }
      if (bus.at > row.at && bus.trip === row.trip) continue;
      const placed = bus.motion.shown !== null || bus.fixed;
      const jump = row.path ? bus.motion.update(row, now) : bus.fixed?.[0] !== row.lon || bus.fixed?.[1] !== row.lat;
      if (jump && placed) bus.born = frame; // fade in at the new place
      Object.assign(bus, { route: row.route, trip: row.trip, at: row.at, gone: null, speed: row.speed ?? 0,
        road: row.path ? new Road(row.path, row.path_from, row.path_to) : null,
        fixed: row.path ? null : [row.lon, row.lat] }); // no path known: it stands where it was seen
      if (!bus.dir || !row.path) {
        const angle = (row.bearing * Math.PI) / 180;
        bus.dir = [Math.cos(angle), Math.sin(angle)]; // MTA's bearing: 0 is east, counted toward north
      }
    }
    for (const [number, bus] of this.buses) if (!seen.has(number) && bus.gone === null) bus.gone = frame;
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
    this.instances = gl.createBuffer();
    this.meshes = {};
    const meshes = { toy: roundedBox(SHAPES.toy, 0.07), paper: roundedBox(SHAPES.paper, 0.02), ground: SQUARE };
    for (const [name, vertices] of Object.entries(meshes)) {
      const vao = gl.createVertexArray();
      const buffer = gl.createBuffer();
      gl.bindVertexArray(vao);
      gl.bindBuffer(gl.ARRAY_BUFFER, buffer);
      gl.bufferData(gl.ARRAY_BUFFER, vertices, gl.STATIC_DRAW);
      this.attributes(gl, [["a_local", 3, 0], ["a_normal", 3, 3]], 6, 0);
      gl.bindBuffer(gl.ARRAY_BUFFER, this.instances);
      this.attributes(gl, [["a_pos", 2, 0], ["a_dir", 2, 2], ["a_solid", 1, 4], ["a_picked", 1, 5], ["a_moving", 1, 6], ["a_seed", 1, 7]], FLOATS, 1);
      this.meshes[name] = { vao, buffer, count: vertices.length / 6 };
    }
    gl.bindVertexArray(null);
    this.uniforms = Object.fromEntries(["u_matrix", "u_size", "u_lift", "u_shape", "u_ground", "u_reach", "u_ghost", "u_style", "u_eye", "u_detail", "u_fade"]
      .map((name) => [name, gl.getUniformLocation(program, name)]));
  }

  attributes(gl, list, floats, divisor) {
    for (const [name, size, offset] of list) {
      const location = gl.getAttribLocation(this.program, name);
      if (location < 0) continue; // the compiler drops what a shader doesn't use
      gl.enableVertexAttribArray(location);
      gl.vertexAttribPointer(location, size, gl.FLOAT, false, floats * 4, offset * 4);
      gl.vertexAttribDivisor(location, divisor);
    }
  }

  onRemove(map, gl) {
    gl.deleteProgram(this.program);
    gl.deleteBuffer(this.instances);
    for (const { vao, buffer } of Object.values(this.meshes)) {
      gl.deleteVertexArray(vao);
      gl.deleteBuffer(buffer);
    }
  }

  /** Move every bus to where it should be now, and fill the list the graphics card draws. */
  step() {
    const frame = performance.now() / 1000;
    const dt = this.lastFrame === null ? 0 : Math.min(0.25, frame - this.lastFrame);
    this.lastFrame = frame;
    const now = Date.now() / 1000 + this.clockOffset;
    if (this.data.length < this.buses.size * FLOATS) this.data = new Float32Array(this.buses.size * FLOATS * 2);
    let count = 0;
    for (const [number, bus] of this.buses) {
      const solid = solidity(now - bus.at);
      if (solid === 0 || (bus.gone !== null && frame - bus.gone > FADE_SECONDS)) {
        this.buses.delete(number);
        continue;
      }
      let place = bus.fixed;
      let moving = 0;
      if (bus.road) {
        const before = bus.motion.shown;
        const meters = bus.motion.advance(now, dt);
        place = bus.road.at(meters);
        bus.dir = bus.road.heading(meters) ?? bus.dir;
        moving = before === null || !dt ? Math.min(1, bus.speed / 8) : Math.min(1, (meters - before) / dt / 8);
        bus.pace = bus.pace === undefined ? moving : bus.pace + (moving - bus.pace) * Math.min(1, dt * 2);
      }
      const x = mercatorX(place[0]) - ORIGIN[0];
      const y = mercatorY(place[1]) - ORIGIN[1];
      bus.x = x;
      bus.y = y;
      const leaving = bus.gone === null ? 1 : 1 - (frame - bus.gone) / FADE_SECONDS;
      this.data.set([x, y, bus.dir[0], -bus.dir[1], solid * Math.min(1, (frame - bus.born) / FADE_SECONDS) * Math.max(0, leaving),
        number === this.picked ? 1 : 0, bus.pace ?? 0, 0], count * FLOATS);
      count += 1;
    }
    return count;
  }

  render(gl, options) {
    const zoom = this.map.getZoom();
    if (!this.options.visible || zoom < BUSES_FROM_ZOOM || !this.buses.size) return;
    const count = this.step();
    if (!count) return;
    const m = options.defaultProjectionData.mainMatrix;
    const matrix = Float32Array.from(m);
    for (let i = 0; i < 4; i++) matrix[12 + i] = m[12 + i] + ORIGIN[0] * m[i] + ORIGIN[1] * m[4 + i];
    this.matrix = matrix;
    const { style, graphics } = this.options;
    const bearing = (this.map.getBearing() * Math.PI) / 180;
    const pitch = (this.map.getPitch() * Math.PI) / 180;
    const { uniforms: u } = this;

    gl.useProgram(this.program);
    gl.uniformMatrix4fv(u.u_matrix, false, matrix);
    gl.uniform1f(u.u_size, lengthPixels(zoom) / (512 * 2 ** zoom));
    gl.uniform1f(u.u_lift, 1 / METERS_PER_UNIT);
    gl.uniform3fv(u.u_shape, SHAPES[style]);
    gl.uniform1i(u.u_style, STYLE_NUMBER[style]);
    gl.uniform3f(u.u_eye, -Math.sin(bearing) * Math.sin(pitch), Math.cos(bearing) * Math.sin(pitch), Math.cos(pitch));
    gl.uniform1f(u.u_detail, Math.min(1, Math.max(0, (zoom - 14.6) / 0.9)));
    gl.uniform1f(u.u_fade, Math.min(1, (zoom - BUSES_FROM_ZOOM) / 0.4));
    gl.bindBuffer(gl.ARRAY_BUFFER, this.instances);
    gl.bufferData(gl.ARRAY_BUFFER, this.data.subarray(0, count * FLOATS), gl.DYNAMIC_DRAW);

    gl.enable(gl.DEPTH_TEST);
    gl.depthFunc(gl.LEQUAL);
    gl.enable(gl.BLEND);
    gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
    const draw = (mesh, ghost = false) => {
      gl.uniform1i(u.u_ground, mesh === "ground" ? 1 : 0);
      gl.uniform1i(u.u_ghost, ghost ? 1 : 0);
      gl.bindVertexArray(this.meshes[mesh].vao);
      gl.drawArraysInstanced(gl.TRIANGLES, 0, this.meshes[mesh].count, count);
    };
    gl.depthMask(false);
    gl.uniform1f(u.u_reach, style === "streak" ? 1.9 : 0.72);
    if (style === "streak" || graphics === "high" || this.picked) draw("ground");
    if (style !== "streak") {
      if (graphics === "high") {
        gl.depthFunc(gl.GREATER); // only what a building hides
        draw(style, true);
        gl.depthFunc(gl.LEQUAL);
      }
      gl.depthMask(true);
      draw(style);
    }
    gl.depthMask(true);
    gl.bindVertexArray(null);
  }

  /** The bus closest to a point on the screen (within `reach` pixels), or null. */
  busAt(point, reach = 20) {
    if (!this.matrix || !this.animating) return null;
    const canvas = this.map.getCanvas();
    const m = this.matrix;
    let best = null;
    for (const [number, bus] of this.buses) {
      if (bus.x === undefined || bus.gone !== null) continue;
      const w = m[3] * bus.x + m[7] * bus.y + m[15];
      if (w <= 0) continue;
      const sx = ((m[0] * bus.x + m[4] * bus.y + m[12]) / w + 1) * 0.5 * canvas.clientWidth;
      const sy = (1 - (m[1] * bus.x + m[5] * bus.y + m[13]) / w) * 0.5 * canvas.clientHeight;
      const away = Math.hypot(sx - point.x, sy - point.y);
      if (away <= reach && (!best || away < best.away)) best = { number, away };
    }
    return best?.number ?? null;
  }
}
