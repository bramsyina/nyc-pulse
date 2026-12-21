// Little clouds over the street-level map, drawn by our own WebGL layer.
//
// sky.js decides which clouds there are; this file draws them. Each cloud is
// a flat card that always faces you (a "billboard"), CLOUD_ALTITUDE_M above
// the ground, with its shape drawn in the fragment shader: five overlapping
// puffs, placed by the cloud's own seed. Rain and snow clouds get a second
// card hanging under them with falling streaks or flakes; more for heavier
// rain. Clouds never catch a tap (a custom layer doesn't take pointer events)
// and fade as you zoom in close.
//
// Three looks (?look=puffy|sticker|painterly): soft 3D-ish puffs (default),
// flat stickers with a white outline, or soft painted blobs.

import { compile, mercatorX, mercatorY, ORIGIN } from "./trains.js";
import { CLOUD_ALTITUDE_M, skyScene, toLonLat } from "./sky.js";

export const CLOUD_LOOKS = ["puffy", "sticker", "painterly"];
const EARTH = 40_075_016.7;

const CLOUD_VERTEX = `#version 300 es
uniform mat4 u_matrix;
uniform vec2 u_viewport;      // half the drawing buffer, in pixels
uniform float u_px_per_unit;  // screen pixels per mercator unit at the middle of the screen
uniform float u_center_w;
uniform float u_altitude;     // mercator units
uniform float u_fade;
in vec2 a_corner;             // -1..1
in vec2 a_pos;                // mercator, relative to ORIGIN
in float a_size;              // radius, mercator units
in float a_seed;
in float a_shade;
in float a_snow;
out vec2 v_uv;
out float v_seed;
out float v_shade;
out float v_alpha;
out float v_snow;
void main() {
  vec4 center = u_matrix * vec4(a_pos, u_altitude, 1.0);
  float perspective = u_center_w / max(center.w, 1e-6);
  float radius = a_size * u_px_per_unit * perspective;          // pixels
  vec2 half_size = vec2(radius * 1.5, radius);                   // clouds are wider than tall
  gl_Position = center + vec4(a_corner * half_size / u_viewport * center.w, 0.0, 0.0);
  gl_Position.z = 0.0;
  v_uv = a_corner * vec2(1.5, 1.0);
  v_seed = a_seed;
  v_shade = a_shade;
  v_snow = a_snow;
  // A cloud filling much of the screen (you're right under it) fades away.
  float screen = radius / u_viewport.y;
  v_alpha = u_fade * clamp(1.5 - screen * 2.0, 0.0, 1.0) * step(0.0, center.w);
}`;

const CLOUD_FRAGMENT = `#version 300 es
precision mediump float;
uniform int u_look;    // 0 puffy, 1 sticker, 2 painterly
uniform float u_time;
in vec2 v_uv;
in float v_seed;
in float v_shade;
in float v_alpha;
in float v_snow;
out vec4 fragColor;

float hash(float n) { return fract(sin(n) * 43758.5453); }

// Distance-like field of five puffs: > 0 inside the cloud. The puffs are
// joined with a smooth maximum, so there are no creases where they meet.
float cloud(vec2 p) {
  float field = -1.0;
  for (int i = 0; i < 5; i++) {
    float fi = float(i);
    float x = -1.0 + fi * 0.5 + (hash(v_seed * 91.0 + fi) - 0.5) * 0.25;
    float y = (i == 1 || i == 3) ? 0.18 + hash(v_seed * 37.0 + fi) * 0.15 : -0.12;
    float r = (i == 2) ? 0.62 : (i == 1 || i == 3) ? 0.48 : 0.38;
    r *= 0.85 + 0.3 * hash(v_seed * 13.0 + fi);
    float d = 1.0 - length(p - vec2(x, y)) / r;
    float k = 0.25; // smooth maximum
    float h = clamp(0.5 + 0.5 * (d - field) / k, 0.0, 1.0);
    field = mix(field, d, h) + k * h * (1.0 - h);
  }
  // A flat-ish, soft bottom, like real fair-weather clouds.
  return min(field, (p.y + 0.5) * 1.6);
}

void main() {
  vec2 p = v_uv;
  p.x += sin(u_time * 0.15 + v_seed * 6.28) * 0.02; // a gentle breathing
  float d = cloud(p);
  // Light comes from above: one smooth gradient over the whole cloud (no seams).
  float light = clamp(0.5 + 0.55 * p.y, 0.0, 1.0);
  vec3 white = vec3(0.985, 0.99, 1.0);
  vec3 storm = mix(vec3(0.42, 0.47, 0.6), vec3(0.62, 0.6, 0.82), v_snow);   // rain grey-blue, snow lilac
  vec3 body = mix(white, storm, v_shade);
  float alpha;
  vec3 color;
  if (u_look == 1) {            // sticker: flat, with a white outline
    float inside = smoothstep(0.0, 0.04, d);
    float edge = smoothstep(-0.14, -0.08, d) - inside;
    color = mix(body * (0.94 + 0.06 * step(0.0, p.y)), vec3(1.0), edge);
    alpha = max(inside, edge);
  } else if (u_look == 2) {     // painterly: soft edges, a little grain
    float grain = hash(floor(p.x * 40.0) + floor(p.y * 40.0) * 57.0 + v_seed * 100.0);
    alpha = smoothstep(-0.05, 0.45, d + grain * 0.08);
    color = body * (0.9 + 0.12 * light) + grain * 0.03;
  } else {                      // puffy: lit from above, a shadowed underside, a glossy rim on top
    alpha = smoothstep(0.0, 0.1, d);
    color = body * mix(0.8, 1.04, light);
    float rim = smoothstep(0.3, 0.04, d) * smoothstep(0.0, 0.5, p.y); // just inside the upper outline
    color += vec3(0.16) * rim * (1.0 - 0.6 * v_shade);
  }
  // Solid bodies: see-through clouds would show darker lens shapes where they overlap.
  alpha *= v_alpha;
  if (alpha < 0.01) discard;
  fragColor = vec4(min(color, vec3(1.0)) * alpha, alpha);
}`;

const FALL_VERTEX = `#version 300 es
uniform mat4 u_matrix;
uniform vec2 u_viewport;
uniform float u_px_per_unit;
uniform float u_center_w;
uniform float u_altitude;
uniform float u_fade;
in vec2 a_corner;   // x -1..1, y -1 (ground) .. 1 (cloud)
in vec2 a_pos;
in float a_size;
in float a_seed;
in float a_fall;
in float a_snow;
out vec2 v_uv;
out float v_seed;
out float v_fall;
out float v_snow;
out float v_alpha;
void main() {
  float up = a_corner.y * 0.5 + 0.5;
  vec4 top = u_matrix * vec4(a_pos, u_altitude, 1.0);
  vec4 ground = u_matrix * vec4(a_pos, 0.0, 1.0);
  float radius = a_size * u_px_per_unit * u_center_w / max(top.w, 1e-6);   // pixels
  vec2 t = top.xy / top.w;
  vec2 g = ground.xy / max(ground.w, 1e-6);
  // Seen from high up the ground sits right behind the cloud; let the rain
  // always hang well below it on screen, so you can see it fall.
  g.y = min(g.y, t.y - radius * 2.5 / u_viewport.y);
  vec2 p = mix(g, t, up);
  p.x += a_corner.x * radius * 0.95 / u_viewport.x;
  gl_Position = vec4(p, 0.0, 1.0);
  v_uv = vec2(a_corner.x, up);
  v_seed = a_seed;
  v_fall = a_fall;
  v_snow = a_snow;
  v_alpha = u_fade * step(0.0, top.w) * clamp(1.5 - radius / u_viewport.y * 2.0, 0.0, 1.0);
}`;

const FALL_FRAGMENT = `#version 300 es
precision mediump float;
uniform float u_time;
in vec2 v_uv;
in float v_seed;
in float v_fall;
in float v_snow;
in float v_alpha;
out vec4 fragColor;
float hash(float n) { return fract(sin(n) * 43758.5453); }
void main() {
  // Thinner towards the sides; it fades out near the ground and starts under the cloud's middle.
  float shape = (1.0 - v_uv.x * v_uv.x) * smoothstep(0.0, 0.3, v_uv.y) * smoothstep(1.0, 0.72, v_uv.y);
  float alpha;
  vec3 color;
  if (v_snow > 0.5) {
    // Flakes: a grid of dots drifting down and sideways.
    vec2 g = vec2(v_uv.x * 9.0, v_uv.y * 14.0 + u_time * 0.35);
    vec2 cell = floor(g);
    float present = step(1.0 - v_fall * 0.8, hash(cell.x * 17.0 + cell.y * 131.0 + v_seed * 50.0));
    vec2 f = fract(g) - 0.5 + 0.25 * vec2(sin(u_time + cell.y), 0.0);
    alpha = present * smoothstep(0.22, 0.1, length(f)) * 0.9;
    color = vec3(1.0);
  } else {
    // Streaks: columns of short lines sliding down; heavier rain = more of them.
    float columns = 22.0;
    float col = floor((v_uv.x + 1.0) * 0.5 * columns);
    float present = step(1.0 - v_fall, hash(col * 7.0 + v_seed * 40.0));
    float speed = 1.6 + hash(col * 3.0) * 0.8;
    float y = fract(v_uv.y * 3.0 + u_time * speed + hash(col) * 7.0);
    float line = smoothstep(0.0, 0.05, y) * smoothstep(0.42, 0.3, y);
    float thin = 1.0 - smoothstep(0.08, 0.3, abs(fract((v_uv.x + 1.0) * 0.5 * columns) - 0.5));
    alpha = present * line * thin * 0.9;
    color = vec3(0.16, 0.46, 0.98); // a clear blue: readable over the city and over the dark clouds
  }
  alpha *= shape * v_alpha;
  if (alpha < 0.01) discard;
  fragColor = vec4(color * alpha, alpha);
}`;

const CLOUD_FLOATS = 7; // pos 2, size, seed, shade, snow, fall

function program(gl, vertex, fragment) {
  const p = gl.createProgram();
  gl.attachShader(p, compile(gl, gl.VERTEX_SHADER, vertex));
  gl.attachShader(p, compile(gl, gl.FRAGMENT_SHADER, fragment));
  gl.linkProgram(p);
  if (!gl.getProgramParameter(p, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(p));
  return p;
}

export class CloudsLayer {
  constructor() {
    this.id = "sky-clouds";
    this.type = "custom";
    this.renderingMode = "2d";
    this.options = { visible: false, look: "puffy", graphics: "high" };
    this.weather = { hour: null, cells: [], step: 0.01, stale: true };
    this.data = new Float32Array(0);
    this.count = 0;
    this.started = performance.now();
  }

  configure(options) {
    Object.assign(this.options, options);
    this.map?.triggerRepaint();
  }

  /** hour: the forecast hour for the middle of the map; radar: from /api/weather/now. */
  setWeather(hour, radar) {
    this.weather = { hour, cells: radar?.cells ?? [], step: radar?.step ?? 0.01, stale: !radar || radar.stale };
    this.map?.triggerRepaint();
  }

  /** Is anything in the sky? (Then the map keeps repainting, so clouds drift.) */
  get busy() {
    return this.options.visible && this.count > 0;
  }

  onAdd(map, gl) {
    this.map = map;
    this.cloudProgram = program(gl, CLOUD_VERTEX, CLOUD_FRAGMENT);
    this.fallProgram = program(gl, FALL_VERTEX, FALL_FRAGMENT);
    this.corners = gl.createBuffer();
    gl.bindBuffer(gl.ARRAY_BUFFER, this.corners);
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 1, -1, -1, 1, 1, 1]), gl.STATIC_DRAW);
    this.instances = gl.createBuffer();
    this.vaos = {
      cloud: this.vao(gl, this.cloudProgram, ["a_pos", 2, 0], ["a_size", 1, 2], ["a_seed", 1, 3], ["a_shade", 1, 4], ["a_snow", 1, 5]),
      fall: this.vao(gl, this.fallProgram, ["a_pos", 2, 0], ["a_size", 1, 2], ["a_seed", 1, 3], ["a_snow", 1, 5], ["a_fall", 1, 6]),
    };
  }

  vao(gl, prog, ...attributes) {
    const vao = gl.createVertexArray();
    gl.bindVertexArray(vao);
    gl.bindBuffer(gl.ARRAY_BUFFER, this.corners);
    const corner = gl.getAttribLocation(prog, "a_corner");
    gl.enableVertexAttribArray(corner);
    gl.vertexAttribPointer(corner, 2, gl.FLOAT, false, 0, 0);
    gl.bindBuffer(gl.ARRAY_BUFFER, this.instances);
    for (const [name, size, offset] of attributes) {
      const location = gl.getAttribLocation(prog, name);
      if (location < 0) continue;
      gl.enableVertexAttribArray(location);
      gl.vertexAttribPointer(location, size, gl.FLOAT, false, CLOUD_FLOATS * 4, offset * 4);
      gl.vertexAttribDivisor(location, 1);
    }
    gl.bindVertexArray(null);
    return vao;
  }

  onRemove(map, gl) {
    gl.deleteProgram(this.cloudProgram);
    gl.deleteProgram(this.fallProgram);
    gl.deleteBuffer(this.corners);
    gl.deleteBuffer(this.instances);
    for (const vao of Object.values(this.vaos)) gl.deleteVertexArray(vao);
  }

  /** Fill the instance buffer for this moment and view; matrix: to sort far to near. */
  build(zoom, matrix) {
    const bounds = this.map.getBounds();
    const view = [bounds.getWest(), bounds.getSouth(), bounds.getEast(), bounds.getNorth()];
    const scene = skyScene({ ...this.weather, view, zoom, seconds: Date.now() / 1000 });
    const unitsPerMeter = 1 / (EARTH * Math.cos((40.73 * Math.PI) / 180));
    // Far clouds first, so nearer ones cover them (otherwise a far cloud drawn
    // later would cut the top off a near one). Rain clouds stay last, together.
    const placed = scene.clouds.map((cloud) => {
      const [lon, lat] = toLonLat(cloud.x, cloud.y);
      const x = mercatorX(lon) - ORIGIN[0];
      const y = mercatorY(lat) - ORIGIN[1];
      return { cloud, x, y, depth: matrix[3] * x + matrix[7] * y + matrix[15] };
    });
    placed.sort((a, b) => (a.cloud.fall > 0) - (b.cloud.fall > 0) || b.depth - a.depth);
    const clouds = placed.map((p) => p.cloud);
    if (this.data.length < clouds.length * CLOUD_FLOATS) this.data = new Float32Array(clouds.length * CLOUD_FLOATS * 2);
    placed.forEach(({ cloud, x, y }, n) => {
      this.data.set([x, y, cloud.size * unitsPerMeter, cloud.seed, cloud.shade, cloud.snow ? 1 : 0, cloud.fall], n * CLOUD_FLOATS);
    });
    this.count = clouds.length;
    this.falling = clouds.filter((c) => c.fall > 0).length;
    // Rain clouds come last in the list, so the falling ones are the buffer's tail.
    this.firstFalling = clouds.length - this.falling;
    return scene.fade;
  }

  render(gl, options) {
    if (!this.options.visible) return;
    const zoom = this.map.getZoom();
    const m = options.defaultProjectionData.mainMatrix;
    const matrix = Float32Array.from(m);
    for (let i = 0; i < 4; i++) matrix[12 + i] = m[12 + i] + ORIGIN[0] * m[i] + ORIGIN[1] * m[4 + i];
    const fade = this.build(zoom, matrix);
    if (!this.count) return;
    const center = this.map.getCenter();
    const cx = mercatorX(center.lng) - ORIGIN[0];
    const cy = mercatorY(center.lat) - ORIGIN[1];
    const unitsPerMeter = 1 / (EARTH * Math.cos((center.lat * Math.PI) / 180));
    const altitude = CLOUD_ALTITUDE_M * unitsPerMeter;
    const centerW = matrix[3] * cx + matrix[7] * cy + matrix[11] * altitude + matrix[15];
    const pixelRatio = gl.drawingBufferWidth / this.map.getCanvas().clientWidth;
    const pxPerUnit = 512 * 2 ** zoom * pixelRatio;
    const time = (performance.now() - this.started) / 1000;
    const low = this.options.graphics === "low";

    gl.bindBuffer(gl.ARRAY_BUFFER, this.instances);
    gl.bufferData(gl.ARRAY_BUFFER, this.data.subarray(0, this.count * CLOUD_FLOATS), gl.DYNAMIC_DRAW);
    gl.disable(gl.DEPTH_TEST);
    gl.enable(gl.BLEND);
    gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA); // premultiplied alpha

    const shared = (prog, seconds) => {
      gl.useProgram(prog);
      const u = (name) => gl.getUniformLocation(prog, name);
      gl.uniformMatrix4fv(u("u_matrix"), false, matrix);
      gl.uniform2f(u("u_viewport"), gl.drawingBufferWidth / 2, gl.drawingBufferHeight / 2);
      gl.uniform1f(u("u_px_per_unit"), pxPerUnit);
      gl.uniform1f(u("u_center_w"), centerW);
      gl.uniform1f(u("u_altitude"), altitude);
      gl.uniform1f(u("u_fade"), fade);
      gl.uniform1f(u("u_time"), seconds);
      return u;
    };
    const u = shared(this.cloudProgram, low ? 0 : time); // GFX Low: no breathing
    gl.uniform1i(u("u_look"), Math.max(0, CLOUD_LOOKS.indexOf(this.options.look)));
    gl.bindVertexArray(this.vaos.cloud);
    this.drawInstances(gl, 0, this.count);
    // Then the rain and snow, falling from under the clouds. Also on GFX Low: phones
    // start there, and how hard it rains should be easy to see on every device.
    if (this.falling) {
      shared(this.fallProgram, time);
      gl.bindVertexArray(this.vaos.fall);
      this.drawInstances(gl, this.firstFalling, this.falling);
    }
    gl.bindVertexArray(null);
  }

  // Instanced draw of `count` clouds starting at `first` (WebGL2 has no base
  // instance, so the attribute pointers are moved instead).
  drawInstances(gl, first, count) {
    if (first) {
      const prog = gl.getParameter(gl.CURRENT_PROGRAM);
      for (const [name, size, offset] of [["a_pos", 2, 0], ["a_size", 1, 2], ["a_seed", 1, 3], ["a_shade", 1, 4],
        ["a_snow", 1, 5], ["a_fall", 1, 6]]) {
        const location = gl.getAttribLocation(prog, name);
        if (location >= 0) gl.vertexAttribPointer(location, size, gl.FLOAT, false, CLOUD_FLOATS * 4, (first * CLOUD_FLOATS + offset) * 4);
      }
    }
    gl.drawArraysInstanced(gl.TRIANGLE_STRIP, 0, 4, count);
    if (first) {
      const prog = gl.getParameter(gl.CURRENT_PROGRAM);
      for (const [name, size, offset] of [["a_pos", 2, 0], ["a_size", 1, 2], ["a_seed", 1, 3], ["a_shade", 1, 4],
        ["a_snow", 1, 5], ["a_fall", 1, 6]]) {
        const location = gl.getAttribLocation(prog, name);
        if (location >= 0) gl.vertexAttribPointer(location, size, gl.FLOAT, false, CLOUD_FLOATS * 4, offset * 4);
      }
    }
  }
}
