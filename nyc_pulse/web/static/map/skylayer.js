// The weather over the street-level map, drawn by our own WebGL layer. sky.js decides
// where it's shady and wet; this file draws it. The city always stays readable.
//
//   Shade    one soft veil over the whole screen. For every pixel we work out which place
//            on the ground it shows, so shadows lie on the city and move with it.
//   Rain and snow   many thin streaks or small flakes, each tied to a place on the ground.
//            Zooming out, a finer raster of places slowly makes room for a coarser one, so the
//            screen is always equally full and nothing jumps.
//
// Three looks (?look=shadows|wisps|mist): only the above (default), plus a few thin
// white clouds near the edges of the screen, or plus a light haze over the wet area.

import { compile, mercatorX, mercatorY } from "./trains.js";
import { cellsToDraw, noiseTile, rainLean, RAINS_FROM, SHADE_MIX, shadeAmount, shadeFrom, skyCover, wetField, windDrift } from "./sky.js";

export const SKY_LOOKS = ["shadows", "wisps", "mist"];
const UNITS_PER_METER = 1 / (40_075_016.7 * Math.cos((40.73 * Math.PI) / 180)); // mercator units, at New York's latitude
const NOISE_SIZE = 128;
const SHADE_METERS = [15_000, 9_400]; // how big one tile of each noise picture lies on the ground
const FAR_TIMES = 4; // from far away the pattern is this much bigger: a few soft areas instead of many spots
const SHADE_TURN = 0.6; // the second one is turned (radians), so their rasters never line up
const SETTLE_SECONDS = 1.2; // new weather comes in softly
const TIME_LOOP = 1024; // seconds; every drop falls a whole number of times in it, so the loop can't be seen
const DROP_SPACING = { high: 34, low: 42 }; // screen pixels between drops when it pours
const WISP_SPACING = 300;

// Shared by the shaders: soft lookups in the noise and in the radar picture.
const LOOKUPS = `
precision highp float;
precision highp int;
uniform sampler2D u_noise;
uniform sampler2D u_wet_now;
uniform sampler2D u_wet_before;
uniform vec4 u_box_now;       // south-west corner and size, meters from the middle of the map
uniform vec4 u_box_before;
uniform float u_new;          // 0-1: how far the newest radar picture has come in
uniform bool u_low;

// Reads a picture without its pixels showing (a cubic B-spline in four reads).
vec4 soft(sampler2D picture, vec2 uv) {
  vec2 size = vec2(textureSize(picture, 0));
  vec2 p = uv * size - 0.5;
  vec2 f = fract(p);
  p -= f;
  vec2 w0 = (1.0 - f) * (1.0 - f) * (1.0 - f) / 6.0;
  vec2 w1 = (4.0 - 6.0 * f * f + 3.0 * f * f * f) / 6.0;
  vec2 w3 = f * f * f / 6.0;
  vec2 left = w0 + w1;
  vec2 right = 1.0 - left;
  vec2 a = (p - 0.5 + w1 / left) / size;
  vec2 b = (p + 1.5 + w3 / right) / size;
  return mix(mix(textureLod(picture, b, 0.0), textureLod(picture, vec2(a.x, b.y), 0.0), left.x),
             mix(textureLod(picture, vec2(b.x, a.y), 0.0), textureLod(picture, a, 0.0), left.x), left.y);
}

// wet, tint, fall, snow (see wetField in sky.js) at a place on the ground
vec4 weatherAt(vec2 ground) {
  vec4 now = soft(u_wet_now, (ground - u_box_now.xy) / u_box_now.zw);
  if (u_new < 1.0) now = mix(soft(u_wet_before, (ground - u_box_before.xy) / u_box_before.zw), now, u_new);
  return vec4(now.x, now.yzw / max(now.x, 0.004));
}
`;

const SHADE_VERTEX = `#version 300 es
precision highp float;
uniform mat3 u_to_ground;
out vec3 v_ground;
void main() {
  vec2 corner = vec2(gl_VertexID == 1 ? 3.0 : -1.0, gl_VertexID == 2 ? 3.0 : -1.0); // one triangle over the whole screen
  v_ground = u_to_ground * vec3(corner, 1.0);
  gl_Position = vec4(corner, 0.0, 1.0);
}`;

const SHADE_FRAGMENT = `#version 300 es
${LOOKUPS}
uniform vec2 u_shift_a;       // where the noise pictures lie, in tiles
uniform vec2 u_shift_b;
uniform float u_shade_from;
uniform float u_shade;        // 0-1, while shadows come in or go
uniform float u_center_w;
uniform float u_detail;       // log2 of the meters in a pixel here = this + 1.5 log2(distance)
uniform bool u_wet;
uniform float u_mist;
in vec3 v_ground;
out vec4 color;

const vec3 SHADOW = vec3(0.08, 0.20, 0.36);
const vec3 RAINY = vec3(0.07, 0.24, 0.42);
const vec3 SNOWY = vec3(0.96, 0.98, 1.0);

vec2 noiseAt(vec2 at_a, vec2 at_b) {
  if (u_low) return vec2(textureLod(u_noise, at_a, 0.0).r, textureLod(u_noise, at_b, 0.0).g);
  return vec2(soft(u_noise, at_a).r, soft(u_noise, at_b).g);
}
float mixed(vec2 noise) {
  return dot(noise, vec2(${SHADE_MIX}));
}
float shadowOf(vec2 noise) {
  return smoothstep(u_shade_from - 0.13, u_shade_from + 0.17, mixed(noise));
}

void main() {
  if (v_ground.z <= 0.0) discard; // above the horizon
  vec2 ground = v_ground.xy / v_ground.z;
  float distance = 1.0 / v_ground.z;
  float near = 1.0 - smoothstep(5.0, 9.0, distance / u_center_w); // nothing at the horizon

  mat2 turn = mat2(cos(${SHADE_TURN}), sin(${SHADE_TURN}), -sin(${SHADE_TURN}), cos(${SHADE_TURN}));
  vec2 at_a = u_shift_a + ground / ${SHADE_METERS[0].toFixed(1)};
  vec2 at_b = u_shift_b + turn * ground / ${SHADE_METERS[1].toFixed(1)};
  float far = smoothstep(3.7, 5.0, u_detail + 1.5 * log2(distance));
  vec2 noise = vec2(0.0);
  float shadow = 0.0;
  if (far < 1.0) {
    noise = noiseAt(at_a, at_b);
    shadow = shadowOf(noise);
  }
  if (far > 0.0) {
    vec2 big = noiseAt(at_a / ${FAR_TIMES.toFixed(1)}, at_b / ${FAR_TIMES.toFixed(1)});
    noise = mix(noise, big, far);
    shadow = mix(shadow, shadowOf(big), far);
  }

  vec4 veil = vec4(0.0);
  float wet = 0.0;
  if (u_wet) {
    vec4 weather = weatherAt(ground);
    wet = smoothstep(0.03, 0.62, weather.x);
    float tint = wet * weather.y * (0.82 + 0.36 * mixed(noise)); // a little uneven, like real shade
    veil = vec4(mix(RAINY, SNOWY, weather.w), 1.0) * tint;
  }
  float dark = 0.2 * u_shade * shadow * (1.0 - 0.65 * wet); // never two full layers of dark
  veil += vec4(SHADOW, 1.0) * dark * (1.0 - veil.a);
  float haze = u_mist * wet * (0.1 + 0.16 * noise.y);
  veil = vec4(0.93, 0.96, 0.98, 1.0) * haze + veil * (1.0 - haze);
  // A pinch of grain, less than one color step, so soft edges never show bands.
  veil.rgb += (fract(52.98 * fract(dot(gl_FragCoord.xy, vec2(0.0671, 0.00584)))) - 0.5) / 255.0 * veil.a;
  color = veil * near;
}`;

// Shared by rain, snow and wisps: one instance per place in a raster on the ground.
const PLACES = `${LOOKUPS}
uniform mat3 u_to_screen;
uniform vec2 u_screen;        // in CSS pixels
uniform ivec2 u_first;        // the first place of the raster, counted from the raster's own zero
uniform int u_columns;
uniform vec2 u_start;         // where it lies, meters from the middle of the map
uniform float u_step;         // meters between places
uniform float u_level;
uniform float u_level_zero;   // the level that fits the screen = this + 1.5 log2(distance)
uniform float u_center_w;
uniform float u_time;

// Four fixed random numbers (0-1) for a place.
vec4 dice(ivec2 place, int salt) {
  uvec4 v = uvec4(place & 65535, salt, int(u_level) + 50) * 1664525u + 1013904223u;
  v += v.yzxw * v.wxyz;
  v ^= v >> 16u;
  v += v.ywzx * v.zxyw;
  v ^= v >> 16u;
  return vec4(v & 65535u) / 65535.0;
}
ivec2 cell() {
  return ivec2(gl_InstanceID % u_columns, gl_InstanceID / u_columns);
}
// x, y in CSS pixels from the middle; z = how well this raster fits here (0-1); w = size next to the middle of the map
vec4 project(vec2 ground) {
  vec3 p = u_to_screen * vec3(ground, 1.0);
  if (p.z <= 0.0) return vec4(0.0);
  float fit = 1.0 - abs(u_level - (u_level_zero + 1.5 * log2(p.z)));
  return vec4(p.xy / p.z * u_screen * 0.5, clamp(fit, 0.0, 1.0), clamp(sqrt(u_center_w / p.z), 0.6, 1.25));
}
`;

const FALL_VERTEX = `#version 300 es
${PLACES}
uniform float u_lean;
uniform float u_scale;
out vec2 v_uv;
flat out float v_alpha;
flat out float v_snow;
flat out float v_thin;        // half the width in pixels

void main() {
  gl_Position = vec4(2.0, 2.0, 0.0, 1.0); // outside the screen, unless something falls here
  v_uv = vec2(gl_VertexID % 2, gl_VertexID / 2) * 2.0 - 1.0;
  v_alpha = v_snow = v_thin = 0.0;
  ivec2 place = u_first + cell();
  vec4 a = dice(place, 0);
  vec2 middle = u_start + (vec2(cell()) + 0.5) * u_step;
  vec4 weather = weatherAt(middle);
  if (weather.x < ${RAINS_FROM[0]}) return;
  v_snow = step(a.x, weather.w);

  // How often it falls is a whole number of times per TIME_LOOP. Each time in another spot.
  float turns = u_time * (v_snow > 0.5 ? 8.0 + floor(a.y * 8.0) : 130.0 + floor(a.y * 56.0)) / 64.0 + a.z;
  float part = fract(turns);
  vec4 b = dice(place, 1 + int(floor(turns)) % 16);
  vec2 ground = middle + (b.xy - 0.5) * u_step;
  vec4 at = project(ground);
  float chance = at.z * weather.z * smoothstep(${RAINS_FROM[0]}, ${RAINS_FROM[1]}, weather.x);
  float shown = smoothstep(a.w, a.w + 0.12, chance * 1.12);
  if (shown <= 0.0) return;
  shown *= smoothstep(0.0, 0.18, part) * smoothstep(1.0, 0.86, part);

  float size = at.w * u_scale;
  vec2 down = normalize(vec2(u_lean, -1.0));
  vec2 middle_px;
  vec2 along;
  if (v_snow > 0.5) {
    middle_px = at.xy - down * (1.0 - part) * 70.0 * size + vec2(sin((part + b.z) * 9.0) * 6.0 * size, 0.0);
    v_thin = (1.4 + 1.5 * b.w) * mix(0.8, 1.0, size);
    along = vec2(0.0, v_thin + 1.0);
    v_alpha = 0.95 * shown;
  } else {
    // Harder rain falls further in the same time (so: faster), in longer streaks.
    float hard = weather.z;
    float half_length = (5.0 + 8.0 * hard) * (0.75 + 0.5 * b.w) * size;
    middle_px = at.xy - down * ((1.0 - part) * (90.0 + 130.0 * hard) * size + half_length);
    v_thin = 0.55 + 0.2 * hard;
    along = -down * half_length;
    v_alpha = (0.55 + 0.25 * hard) * shown;
  }
  vec2 across = normalize(vec2(-along.y, along.x)) * (v_thin + 1.0);
  gl_Position = vec4((middle_px + along * v_uv.y + across * v_uv.x) / (u_screen * 0.5), 0.0, 1.0);
}`;

const FALL_FRAGMENT = `#version 300 es
precision highp float;
in vec2 v_uv;
flat in float v_alpha;
flat in float v_snow;
flat in float v_thin;
out vec4 color;
void main() {
  if (v_snow > 0.5) {
    // A white flake with a whisper of cool shade around it, or it'd vanish over white roofs.
    float r = length(v_uv);
    float edge = v_thin / (v_thin + 1.0);
    float flake = 1.0 - smoothstep(edge * 0.45, edge, r);
    float rim = 0.22 * (1.0 - smoothstep(edge * 0.6, 1.0, r));
    color = (vec4(1.0) * flake + vec4(0.42, 0.55, 0.66, 1.0) * rim * (1.0 - flake)) * v_alpha;
    return;
  }
  // A light streak with a thin darker side, so it shows on dark water and on white roofs.
  float x = v_uv.x * (v_thin + 1.0);
  float light = 1.0 - smoothstep(v_thin - 0.5, v_thin + 0.5, abs(x + 0.35));
  float dark = 0.5 * (1.0 - smoothstep(v_thin - 0.5, v_thin + 0.5, abs(x - 0.5)));
  float along = smoothstep(1.0, -0.55, v_uv.y) * smoothstep(-1.0, -0.8, v_uv.y); // the tail fades out
  color = (vec4(0.90, 0.96, 1.0, 1.0) * light + vec4(0.14, 0.32, 0.50, 1.0) * dark * (1.0 - light)) * v_alpha * along;
}`;

const WISP_VERTEX = `#version 300 es
${PLACES}
uniform float u_cover;
out vec2 v_uv;
out vec2 v_screen;
flat out vec4 v_seed;
flat out float v_alpha;
void main() {
  gl_Position = vec4(2.0, 2.0, 0.0, 1.0);
  v_uv = vec2(gl_VertexID % 2, gl_VertexID / 2) * 2.0 - 1.0;
  v_alpha = 0.0;
  v_screen = vec2(0.0);
  v_seed = dice(u_first + cell(), 7);
  if (v_seed.x > u_cover) return;
  vec4 at = project(u_start + (vec2(cell()) + 0.2 + 0.6 * v_seed.yz) * u_step);
  if (at.z <= 0.0) return;
  v_alpha = smoothstep(0.0, 0.5, at.z);
  float width = (85.0 + 70.0 * v_seed.w) * min(1.0, at.w);
  v_screen = (at.xy + v_uv * vec2(width, width * 0.36)) / (u_screen * 0.5);
  gl_Position = vec4(v_screen, 0.0, 1.0);
}`;

const WISP_FRAGMENT = `#version 300 es
precision highp float;
uniform sampler2D u_noise;
in vec2 v_uv;
in vec2 v_screen;
flat in vec4 v_seed;
flat in float v_alpha;
out vec4 color;
void main() {
  float torn = texture(u_noise, v_seed.yz + v_uv * vec2(0.11, 0.075)).r * 0.6 + texture(u_noise, v_seed.wy + v_uv * vec2(0.16, 0.2)).g * 0.4;
  float body = 1.0 - length(v_uv * vec2(1.0, 1.0 + 0.25 * sign(-v_uv.y)));
  float cloud = smoothstep(0.1, 0.85, body * 1.25 + (torn - 0.5) * 1.1) * smoothstep(0.0, 0.25, body);
  vec2 off = abs(v_screen);
  float edge = smoothstep(0.6, 0.86, max(off.x, off.y)); // only near the edges of the screen, never over the middle
  color = vec4(1.0) * 0.68 * cloud * edge * v_alpha;
}`;

class Program {
  constructor(gl, vertex, fragment) {
    this.gl = gl;
    this.program = gl.createProgram();
    gl.attachShader(this.program, compile(gl, gl.VERTEX_SHADER, vertex));
    gl.attachShader(this.program, compile(gl, gl.FRAGMENT_SHADER, fragment));
    gl.linkProgram(this.program);
    if (!gl.getProgramParameter(this.program, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(this.program));
    this.places = {};
    const count = gl.getProgramParameter(this.program, gl.ACTIVE_UNIFORMS);
    for (let i = 0; i < count; i++) {
      const { name, type } = gl.getActiveUniform(this.program, i);
      this.places[name] = { type, at: gl.getUniformLocation(this.program, name) };
    }
  }

  /** Start using it, with these values. A name this shader doesn't have is skipped. */
  use(values) {
    this.gl.useProgram(this.program);
    this.set(values);
  }

  set(values) {
    const gl = this.gl;
    for (const [name, value] of Object.entries(values)) {
      const place = this.places[name];
      if (!place) continue;
      if (place.type === gl.FLOAT) gl.uniform1f(place.at, value);
      else if (place.type === gl.FLOAT_VEC2) gl.uniform2fv(place.at, value);
      else if (place.type === gl.FLOAT_VEC4) gl.uniform4fv(place.at, value);
      else if (place.type === gl.INT_VEC2) gl.uniform2iv(place.at, value);
      else if (place.type === gl.FLOAT_MAT3) gl.uniformMatrix3fv(place.at, false, value);
      else gl.uniform1i(place.at, value); // whole numbers, yes/no, and textures
    }
  }
}

export class SkyLayer {
  constructor() {
    this.id = "sky";
    this.type = "custom";
    this.renderingMode = "2d";
    this.options = { visible: false, look: SKY_LOOKS[0], graphics: "high", still: false };
    this.goal = { cover: 0, wind: windDrift(null) }; // where the weather is going
    this.now = null; // where it is now, on its way there
    this.drifted = [0, 0]; // meters
    this.time = 0;
    this.newField = null; // a radar picture to upload at the next frame; null = nothing new
    this.wet = this.wetBefore = false;
    this.fresh = 1;
  }

  /** still: the visitor's device asks for less motion, so nothing moves. */
  configure(options) {
    Object.assign(this.options, options);
    this.map?.triggerRepaint();
  }

  /** hour: the forecast hour for the middle of the map; radar: from /api/weather/now. */
  setWeather(hour, radar) {
    this.goal = { cover: skyCover(hour), wind: windDrift(hour) };
    const cells = cellsToDraw(radar);
    const picture = cells.length ? radar.data_time : "dry";
    if (picture !== this.picture) {
      this.picture = picture;
      this.newField = { field: wetField(cells, radar?.step ?? 0.01) };
    }
    this.map?.triggerRepaint();
  }

  /** Is anything moving in the sky? (Then the map keeps repainting.) */
  get busy() {
    if (!this.options.visible || this.options.still) return false;
    return Boolean(this.newField || this.wet || this.wetBefore || this.goal.cover > 0 || this.now?.cover > 0);
  }

  onAdd(map, gl) {
    this.map = map;
    this.shade = new Program(gl, SHADE_VERTEX, SHADE_FRAGMENT);
    this.falling = new Program(gl, FALL_VERTEX, FALL_FRAGMENT);
    this.wisps = new Program(gl, WISP_VERTEX, WISP_FRAGMENT);
    this.vao = gl.createVertexArray(); // empty: the shaders make their own corners
  }

  onRemove(map, gl) {
    for (const { program } of [this.shade, this.falling, this.wisps]) gl.deleteProgram(program);
    gl.deleteVertexArray(this.vao);
    for (const texture of Object.values(this.textures ?? {})) gl.deleteTexture(texture);
  }

  // Pictures go to the graphics card only inside render(): there MapLibre expects us to change its settings.
  upload(gl) {
    const picture = (texture, format, width, height, data, wrap) => {
      gl.bindTexture(gl.TEXTURE_2D, texture);
      const [internal, plain] = format;
      gl.texImage2D(gl.TEXTURE_2D, 0, internal, width, height, 0, plain, gl.UNSIGNED_BYTE, data);
      for (const side of [gl.TEXTURE_WRAP_S, gl.TEXTURE_WRAP_T]) gl.texParameteri(gl.TEXTURE_2D, side, wrap);
      for (const way of [gl.TEXTURE_MIN_FILTER, gl.TEXTURE_MAG_FILTER]) gl.texParameteri(gl.TEXTURE_2D, way, gl.LINEAR);
    };
    gl.activeTexture(gl.TEXTURE0);
    gl.pixelStorei(gl.UNPACK_ALIGNMENT, 1);
    gl.pixelStorei(gl.UNPACK_FLIP_Y_WEBGL, false);
    gl.pixelStorei(gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL, false);
    const dry = { west: -74, south: 40, east: -73, north: 41, width: 1, height: 1, data: new Uint8Array(4) };
    const wetPicture = (texture, field) => picture(texture, [gl.RGBA8, gl.RGBA], field.width, field.height, field.data, gl.CLAMP_TO_EDGE);
    if (!this.textures) {
      this.textures = { noise: gl.createTexture(), now: gl.createTexture(), before: gl.createTexture() };
      picture(this.textures.noise, [gl.RG8, gl.RG], NOISE_SIZE, NOISE_SIZE, noiseTile(NOISE_SIZE), gl.REPEAT);
      wetPicture(this.textures.now, dry);
      wetPicture(this.textures.before, dry);
      this.field = this.fieldBefore = dry;
    }
    if (this.newField) {
      const { field } = this.newField;
      this.newField = null;
      [this.textures.now, this.textures.before] = [this.textures.before, this.textures.now];
      this.fieldBefore = this.field;
      this.wetBefore = this.wet;
      this.field = field ?? dry;
      this.wet = Boolean(field);
      wetPicture(this.textures.now, this.field);
      this.fresh = 0;
    }
  }

  // Move everything one frame on. New weather (also when you look at another borough) comes in softly.
  tick() {
    const clock = performance.now() / 1000;
    const seconds = Math.min(0.1, clock - (this.clock ?? clock));
    this.clock = clock;
    const { still } = this.options;
    const step = still || !this.now ? 1 : 1 - Math.exp(-seconds / SETTLE_SECONDS);
    const from = this.now ?? this.goal;
    const move = (a, b) => (Math.abs(b - a) < 0.002 ? b : a + (b - a) * step);
    this.now = { cover: move(from.cover, this.goal.cover), wind: from.wind.map((speed, i) => move(speed, this.goal.wind[i])) };
    this.fresh = still ? 1 : Math.min(1, this.fresh + seconds / (2 * SETTLE_SECONDS));
    if (this.fresh === 1) this.wetBefore = false;
    if (still) return;
    this.time = (this.time + seconds) % TIME_LOOP;
    this.drifted = this.drifted.map((meters, i) => meters + this.now.wind[i] * seconds);
  }

  // How the ground lies on the screen: a 3x3 matrix from meters around the middle of the map
  // (east, north) to the screen, and its inverse.
  view(matrix) {
    const center = this.map.getCenter();
    const x = mercatorX(center.lng);
    const y = mercatorY(center.lat);
    const rows = [0, 1, 3];
    const a = rows.map((i) => matrix[i] * UNITS_PER_METER);
    const b = rows.map((i) => -matrix[4 + i] * UNITS_PER_METER);
    const c = rows.map((i) => matrix[12 + i] + x * matrix[i] + y * matrix[4 + i]);
    const cross = (p, q) => [p[1] * q[2] - p[2] * q[1], p[2] * q[0] - p[0] * q[2], p[0] * q[1] - p[1] * q[0]];
    const [bc, ca, ab] = [cross(b, c), cross(c, a), cross(a, b)];
    const size = a[0] * bc[0] + a[1] * bc[1] + a[2] * bc[2];
    const back = [0, 1, 2].flatMap((i) => [bc[i] / size, ca[i] / size, ab[i] / size]);
    const canvas = this.map.getCanvas();
    return { x, y, toScreen: [...a, ...b, ...c], toGround: back, size: Math.abs(size), centerW: c[2], screen: [canvas.clientWidth, canvas.clientHeight] };
  }

  /** Where a radar picture lies, in meters from the middle of the map. */
  box({ west, south, east, north }, view) {
    const meters = (from, to) => (to - from) / UNITS_PER_METER;
    return [meters(view.x, mercatorX(west)), meters(mercatorY(south), view.y),
      meters(mercatorX(west), mercatorX(east)), meters(mercatorY(north), mercatorY(south))];
  }

  // Which raster has its places `spacing` pixels apart: this + 1.5 log2(distance), where 2^level is in meters.
  levelZero({ size, screen }, spacing) {
    return Math.log2(spacing) - 0.5 * Math.log2((size * screen[0] * screen[1]) / 4);
  }

  // The rasters of places that together fill the screen, `spacing` pixels apart. Level n has a
  // place every 2^n meters. Far away in a tilted view a coarser level fits; in between, two
  // levels overlap and one takes over from the other.
  rasters(view, spacing, drifted) {
    const { toGround, centerW } = view;
    const levelZero = this.levelZero(view, spacing);
    const level = (w) => levelZero + 1.5 * Math.log2(w);
    const distance = (level) => 2 ** ((level - levelZero) / 1.5);
    const nearness = (y) => toGround[5] * y + toGround[8]; // 1 / distance, straight up the middle of the screen
    const margin = 1.2; // also what just left the screen, for streaks that still hang into it
    const farthest = Math.max(nearness(margin), 1 / (6 * centerW));
    const result = [];
    for (let n = Math.floor(level(1 / nearness(-margin))); n <= Math.ceil(level(1 / farthest)); n++) {
      // The strip of the screen where this level counts, and the ground under it.
      const heightAt = (w) => (Math.abs(toGround[5] * centerW) < 1e-6 ? null : (1 / w - toGround[8]) / toGround[5]);
      const bottom = Math.max(-margin, heightAt(distance(n - 1)) ?? -margin);
      const top = Math.min(margin, heightAt(Math.min(distance(n + 1), 1 / farthest)) ?? margin);
      if (bottom >= top) continue;
      const corners = [[-margin, bottom], [margin, bottom], [-margin, top], [margin, top]].map(([x, y]) => {
        const w = toGround[2] * x + toGround[5] * y + toGround[8];
        return [0, 1].map((i) => (toGround[i] * x + toGround[3 + i] * y + toGround[6 + i]) / w);
      });
      const step = 2 ** n;
      // The raster's own zero lies at a fixed place in the world, plus what the wind moved it.
      const zero = [-view.x / UNITS_PER_METER + drifted[0], view.y / UNITS_PER_METER + drifted[1]];
      const range = [0, 1].map((i) => corners.map((corner) => Math.floor((corner[i] - zero[i]) / step)));
      const first = range.map((values) => Math.min(...values));
      const [columns, rows] = range.map((values, i) => Math.max(...values) - first[i] + 1);
      if (columns * rows > 40_000) continue; // can't happen in a normal view; never let it hurt
      // Counted within 65,536 places, so the numbers stay small enough for the graphics card.
      result.push({ count: columns * rows, values: {
        u_first: first.map((value) => ((value % 65536) + 65536) % 65536), u_columns: columns, u_start: first.map((value, i) => zero[i] + value * step),
        u_step: step, u_level: n, u_level_zero: levelZero,
      } });
    }
    return result;
  }

  drawPlaces(gl, program, shared, rasters) {
    program.use(shared);
    for (const { count, values } of rasters) {
      program.set(values);
      gl.drawArraysInstanced(gl.TRIANGLE_STRIP, 0, 4, count);
    }
  }

  render(gl, options) {
    if (!this.options.visible) return;
    this.upload(gl);
    this.tick();
    const wet = this.wet || this.wetBefore;
    const { cover } = this.now;
    if (!wet && !(cover > 0)) return;

    const { look, graphics } = this.options;
    const view = this.view(options.defaultProjectionData.mainMatrix);
    const low = graphics === "low";
    [this.textures.noise, this.textures.now, this.textures.before].forEach((texture, unit) => {
      gl.activeTexture(gl.TEXTURE0 + unit);
      gl.bindTexture(gl.TEXTURE_2D, texture);
      gl.bindSampler?.(unit, null);
    });
    gl.bindVertexArray(this.vao);
    gl.disable(gl.DEPTH_TEST);
    gl.disable(gl.CULL_FACE);
    gl.enable(gl.BLEND);
    gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA); // premultiplied alpha

    const shared = {
      u_noise: 0, u_wet_now: 1, u_wet_before: 2, u_low: low, u_new: this.fresh, u_time: this.time,
      u_box_now: this.box(this.field, view), u_box_before: this.box(this.fieldBefore, view),
      u_to_screen: view.toScreen, u_to_ground: view.toGround, u_screen: view.screen, u_center_w: view.centerW,
    };

    // 1. Shade. The noise lies at a fixed place in the world, moved by the wind.
    const ground = [view.x / UNITS_PER_METER - this.drifted[0], -view.y / UNITS_PER_METER - this.drifted[1]];
    const [cos, sin] = [Math.cos(SHADE_TURN), Math.sin(SHADE_TURN)];
    const turned = [cos * ground[0] - sin * ground[1], sin * ground[0] + cos * ground[1]];
    const inTile = (meters, tile) => meters.map((value) => (((value / tile) % FAR_TIMES) + FAR_TIMES) % FAR_TIMES);
    const amount = shadeAmount(cover, wet);
    this.shade.use({
      ...shared, u_detail: this.levelZero(view, 1), u_wet: wet, u_mist: look === "mist" ? 1 : 0,
      u_shift_a: inTile(ground, SHADE_METERS[0]), u_shift_b: inTile(turned, SHADE_METERS[1]),
      u_shade_from: shadeFrom(amount), u_shade: Math.min(1, cover / 0.1),
    });
    gl.drawArrays(gl.TRIANGLES, 0, 3);

    // 2. Rain and snow, where the radar sees it. A bit smaller from far away.
    if (wet) {
      const scale = Math.min(1, Math.max(0.6, 0.6 + (this.map.getZoom() - 10) * 0.13));
      this.drawPlaces(gl, this.falling, { ...shared, u_scale: scale, u_lean: rainLean(this.now.wind, this.map.getBearing()) },
        this.rasters(view, DROP_SPACING[low ? "low" : "high"] * scale, [0, 0]));
    }

    // 3. A few thin clouds near the edges.
    if (look === "wisps" && cover > 0) {
      this.drawPlaces(gl, this.wisps, { ...shared, u_cover: 0.3 + 0.4 * cover }, this.rasters(view, WISP_SPACING, this.drifted));
    }
    gl.bindVertexArray(null);
  }
}
