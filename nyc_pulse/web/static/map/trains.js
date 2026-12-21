// Mini trains: every live train as a small glowing train sliding along its line.
//
// The server tells us, per train, between which two stations it is, when it
// left the one and when it reaches the other (see nyc_pulse/web/trains.py).
// Here we turn that into a position on the drawn track 60 times a second.
// How a train moves when new data arrives (placed directly on first sight,
// never backwards, never past its next station early, catching up smoothly)
// lives in motion.js, which has its own tests.
//
// Drawing is a MapLibre "custom layer": our own small WebGL program that
// draws all trains (and their trails) in one go, as point sprites shaped by
// the fragment shader into a capsule or a round spark.

import { Motion } from "./motion.js";

const FADE_SECONDS = 0.8; // trains fade in when they appear and out when they leave
const HISTORY_POINTS = 48; // remembered positions, for the trail
const HISTORY_STEP_METERS = 12;
const EARTH = 40075016.686; // meters around the equator = 1 mercator unit

// --- coordinates --------------------------------------------------------------

export function mercatorX(lon) {
  return (180 + lon) / 360;
}

export function mercatorY(lat) {
  const sin = Math.sin((lat * Math.PI) / 180);
  return 0.5 - (0.25 * Math.log((1 + sin) / (1 - sin))) / Math.PI;
}

// Positions go to the GPU relative to a point in the middle of the city: the
// GPU only has 32-bit floats, too coarse for whole-world coordinates up close.
export const ORIGIN = [mercatorX(-73.95), mercatorY(40.73)];
const METERS_PER_UNIT = EARTH * Math.cos((40.73 * Math.PI) / 180);

function hexToRgb(hex) {
  const n = parseInt(hex.slice(1), 16);
  return [((n >> 16) & 255) / 255, ((n >> 8) & 255) / 255, (n & 255) / 255];
}

// --- the track ----------------------------------------------------------------

/** The drawn pieces of track, so a train can be placed anywhere along one. */
export class Track {
  constructor(linesGeojson, stationsGeojson) {
    this.pieces = new Map(); // "A27>A28" -> {xs, ys, along, length}
    for (const feature of linesGeojson.features) {
      const key = `${feature.properties.from}>${feature.properties.to}`;
      if (this.pieces.has(key)) continue; // one piece per pair, whatever its colors
      const coords = feature.geometry.coordinates;
      const xs = new Float64Array(coords.length);
      const ys = new Float64Array(coords.length);
      const along = new Float64Array(coords.length);
      coords.forEach(([lon, lat], i) => {
        xs[i] = mercatorX(lon) - ORIGIN[0];
        ys[i] = mercatorY(lat) - ORIGIN[1];
        if (i > 0) along[i] = along[i - 1] + Math.hypot(xs[i] - xs[i - 1], ys[i] - ys[i - 1]);
      });
      this.pieces.set(key, { xs, ys, along, length: along[coords.length - 1] });
    }
    this.stations = new Map();
    for (const feature of stationsGeojson.features) {
      const [lon, lat] = feature.geometry.coordinates;
      this.stations.set(feature.properties.id, [mercatorX(lon) - ORIGIN[0], mercatorY(lat) - ORIGIN[1]]);
    }
  }

  /** Is there drawn track for a leg "from>to"? (Used by motion.js.) */
  hasLeg(leg) {
    return this.routeFor(leg) !== null;
  }

  /** How long a leg is, in meters. (Used by motion.js.) */
  meters(leg) {
    const route = this.routeFor(leg);
    return route ? route.piece.length * METERS_PER_UNIT : 1000;
  }

  /** The track for a leg "from>to": a piece, maybe driven backwards. */
  routeFor(leg) {
    const [from, to] = leg.split(">");
    return this.route(from, to);
  }

  /** The track from one station to the next: a piece, maybe driven backwards. */
  route(from, to) {
    const forward = this.pieces.get(`${from}>${to}`);
    if (forward) return { piece: forward, reversed: false };
    const backward = this.pieces.get(`${to}>${from}`);
    return backward ? { piece: backward, reversed: true } : null;
  }

  /** Point and direction of travel at a fraction (0..1) of a route. */
  pointAt(route, fraction) {
    const { piece, reversed } = route;
    const target = (reversed ? 1 - fraction : fraction) * piece.length;
    let i = 1;
    while (i < piece.along.length - 1 && piece.along[i] < target) i++;
    const start = piece.along[i - 1];
    const span = piece.along[i] - start || 1;
    const t = Math.min(1, Math.max(0, (target - start) / span));
    const dx = piece.xs[i] - piece.xs[i - 1];
    const dy = piece.ys[i] - piece.ys[i - 1];
    const size = Math.hypot(dx, dy) || 1;
    const sign = reversed ? -1 : 1;
    return { x: piece.xs[i - 1] + dx * t, y: piece.ys[i - 1] + dy * t, dx: (sign * dx) / size, dy: (sign * dy) / size };
  }
}

// --- the WebGL program -----------------------------------------------------------

const VERTEX_SHADER = `#version 300 es
uniform mat4 u_matrix;
uniform vec2 u_viewport;
uniform float u_pixel_ratio;
uniform float u_center_w;
in vec2 a_pos;
in vec2 a_dir;
in vec4 a_color;
in float a_size;
in float a_shape;
out vec4 v_color;
out float v_angle;
out float v_shape;
void main() {
  vec4 here = u_matrix * vec4(a_pos, 0.0, 1.0);
  vec4 ahead = u_matrix * vec4(a_pos + a_dir * 2e-6, 0.0, 1.0);
  vec2 screen = (ahead.xy / ahead.w - here.xy / here.w) * u_viewport;
  v_angle = length(screen) > 1e-9 ? atan(screen.y, screen.x) : 0.0;
  gl_Position = here;
  // Smaller in the distance, bigger up close, like real things in a tilted view.
  float perspective = clamp(u_center_w / here.w, 0.3, 1.5);
  gl_PointSize = a_size * u_pixel_ratio * perspective;
  v_color = a_color;
  v_shape = a_shape;
}`;

const FRAGMENT_SHADER = `#version 300 es
precision mediump float;
uniform float u_glow;
in vec4 v_color;
in float v_angle;
in float v_shape;
out vec4 fragColor;
void main() {
  vec2 c = gl_PointCoord * 2.0 - 1.0;
  c.y = -c.y;
  float s = sin(-v_angle);
  float k = cos(-v_angle);
  vec2 p = vec2(k * c.x - s * c.y, s * c.x + k * c.y);
  float d;
  if (v_shape > 0.5) {
    // A capsule pointing along the track: a train car seen from above.
    d = length(vec2(max(abs(p.x) - 0.36, 0.0), p.y)) - 0.19;
  } else {
    d = length(p) - 0.24;
  }
  float body = 1.0 - smoothstep(-0.05, 0.05, d);
  float glow = exp(-max(d, 0.0) * 6.0) * u_glow;
  float alpha = clamp(body + glow * (1.0 - body), 0.0, 1.0) * v_color.a;
  if (alpha < 0.004) discard;
  vec3 color = mix(v_color.rgb, vec3(1.0), body * 0.5); // a hot, bright core
  fragColor = vec4(color * alpha, alpha); // premultiplied alpha
}`;

const FLOATS_PER_POINT = 10; // pos 2, dir 2, color 4, size 1, shape 1

export function compile(gl, type, source) {
  const shader = gl.createShader(type);
  gl.shaderSource(shader, source);
  gl.compileShader(shader);
  if (!gl.getShaderParameter(shader, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(shader));
  return shader;
}

// --- the layer --------------------------------------------------------------------

export class TrainsLayer {
  constructor(track, lineColors) {
    this.id = "mini-trains";
    this.type = "custom";
    this.renderingMode = "2d";
    this.track = track;
    this.colors = Object.fromEntries(Object.entries(lineColors).map(([id, line]) => [id, hexToRgb(line.color)]));
    this.trains = new Map();
    this.clockOffset = 0; // only used if this device's clock is clearly wrong
    this.lastFrame = null;
    this.options = { world: "underground", style: "capsule", trails: true, highlight: null };
    this.data = new Float32Array(0);
  }

  /** world: "underground" | "street"; style: "capsule" | "spark"; trails; highlight: [line ids] or null */
  configure(options) {
    Object.assign(this.options, options);
    this.map?.triggerRepaint();
  }

  /** New positions from /api/map/trains. */
  update(payload) {
    const deviceNow = Date.now() / 1000;
    // Trust this device's clock unless it's far off (the payload may be cached a little).
    this.clockOffset = Math.abs(payload.now - deviceNow) > 90 ? payload.now - deviceNow : 0;
    const seen = new Set();
    for (const [id, line, , from, to, departs, arrives] of payload.trains) {
      seen.add(id);
      let train = this.trains.get(id);
      if (!train) {
        train = { line, motion: new Motion(this.track), history: [], born: performance.now() / 1000, gone: null, x: null, y: null, dx: 0, dy: -1 };
        this.trains.set(id, train);
      }
      const jump = train.motion.update(from ? `${from}>${to}` : null, departs, arrives, to);
      if (jump) {
        // Placed straight at its estimate, without a trail. A train we were
        // already showing fades in at its new place instead of sliding there.
        if (train.x !== null) train.born = performance.now() / 1000;
        train.x = null;
      }
      Object.assign(train, { line, station: this.track.stations.get(to) ?? null, gone: null });
    }
    for (const [id, train] of this.trains) {
      if (!seen.has(id) && train.gone === null) train.gone = performance.now() / 1000;
    }
  }

  onAdd(map, gl) {
    this.map = map;
    const program = gl.createProgram();
    gl.attachShader(program, compile(gl, gl.VERTEX_SHADER, VERTEX_SHADER));
    gl.attachShader(program, compile(gl, gl.FRAGMENT_SHADER, FRAGMENT_SHADER));
    gl.linkProgram(program);
    if (!gl.getProgramParameter(program, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(program));
    this.program = program;
    this.buffer = gl.createBuffer();
    this.vao = gl.createVertexArray();
    gl.bindVertexArray(this.vao);
    gl.bindBuffer(gl.ARRAY_BUFFER, this.buffer);
    const stride = FLOATS_PER_POINT * 4;
    const attributes = [["a_pos", 2, 0], ["a_dir", 2, 2], ["a_color", 4, 4], ["a_size", 1, 8], ["a_shape", 1, 9]];
    for (const [name, size, offset] of attributes) {
      const location = gl.getAttribLocation(program, name);
      gl.enableVertexAttribArray(location);
      gl.vertexAttribPointer(location, size, gl.FLOAT, false, stride, offset * 4);
    }
    gl.bindVertexArray(null);
    this.uniforms = Object.fromEntries(
      ["u_matrix", "u_viewport", "u_pixel_ratio", "u_glow", "u_center_w"].map((name) => [name, gl.getUniformLocation(program, name)]),
    );
  }

  onRemove(map, gl) {
    gl.deleteProgram(this.program);
    gl.deleteBuffer(this.buffer);
    gl.deleteVertexArray(this.vao);
  }

  /** Move every train to where it should be now (see motion.js for the rules). */
  step() {
    const frame = performance.now() / 1000;
    const dt = this.lastFrame === null ? 0 : Math.min(0.25, frame - this.lastFrame);
    this.lastFrame = frame;
    const now = Date.now() / 1000 + this.clockOffset;

    for (const [id, train] of this.trains) {
      if (train.gone !== null && frame - train.gone > FADE_SECONDS) {
        this.trains.delete(id);
        continue;
      }
      const at = train.motion.advance(now, dt);
      const route = at && this.track.routeFor(at.leg);
      let target;
      if (route) {
        target = this.track.pointAt(route, at.fraction);
      } else if (train.station) {
        target = { x: train.station[0], y: train.station[1], dx: train.dx, dy: train.dy };
      } else {
        continue;
      }
      if (train.x === null) train.history = []; // just placed: no trail from somewhere else
      train.x = target.x;
      train.y = target.y;
      train.dx = target.dx;
      train.dy = target.dy;
      const last = train.history[train.history.length - 1];
      if (!last || Math.hypot(train.x - last[0], train.y - last[1]) * METERS_PER_UNIT > HISTORY_STEP_METERS) {
        train.history.push([train.x, train.y]);
        if (train.history.length > HISTORY_POINTS) train.history.shift();
      }
      const age = frame - train.born;
      const leaving = train.gone === null ? 1 : 1 - (frame - train.gone) / FADE_SECONDS;
      train.alpha = Math.min(1, age / FADE_SECONDS) * Math.max(0, leaving);
    }
  }

  /** Fill the vertex data: one sprite per train, plus its trail. */
  buildPoints(zoom) {
    const { world, style, trails, highlight } = this.options;
    const underground = world === "underground";
    // Sizes in CSS pixels, growing gently as you zoom in.
    const scale = Math.pow(2, (zoom - 12) * 0.55);
    const size = Math.min(40, Math.max(9, (style === "capsule" ? 18 : 11) * scale)) * (underground ? 1 : 0.8);
    const metersPerPixel = METERS_PER_UNIT / (512 * Math.pow(2, zoom));
    const trailLength = (underground && trails ? 34 * Math.max(1, scale * 0.8) : 0) * metersPerPixel; // meters
    const trailDots = style === "capsule" ? 9 : 5;

    const points = [];
    for (const train of this.trains.values()) {
      if (train.x === null || !train.alpha) continue;
      const rgb = this.colors[train.line] ?? [1, 0.7, 0.2];
      const dim = highlight && !highlight.includes(train.line) ? 0.12 : 1;
      const alpha = train.alpha * dim * (underground ? 1 : 0.85);

      if (trailLength > 0 && train.history.length > 1) {
        // Walk back along where the train has been, dropping a fading dot every so often.
        const spacing = trailLength / trailDots;
        let walked = 0;
        let next = spacing;
        let [px, py] = [train.x, train.y];
        for (let i = train.history.length - 1; i >= 0 && next <= trailLength; i--) {
          const [hx, hy] = train.history[i];
          const piece = Math.hypot(hx - px, hy - py) * METERS_PER_UNIT;
          while (piece > 0 && walked + piece >= next && next <= trailLength) {
            const t = (next - walked) / piece;
            const fade = 1 - next / trailLength;
            points.push(px + (hx - px) * t, py + (hy - py) * t, train.dx, train.dy,
              rgb[0], rgb[1], rgb[2], alpha * fade * (style === "capsule" ? 0.45 : 0.7),
              size * (style === "capsule" ? 0.55 : 0.75) * (0.55 + 0.45 * fade), 0);
            next += spacing;
          }
          walked += piece;
          [px, py] = [hx, hy];
        }
      }
      points.push(train.x, train.y, train.dx, train.dy, rgb[0], rgb[1], rgb[2], alpha, size, style === "capsule" ? 1 : 0);
    }
    if (this.data.length < points.length) this.data = new Float32Array(points.length * 2);
    this.data.set(points);
    return points.length / FLOATS_PER_POINT;
  }

  render(gl, options) {
    if (!this.trains.size || this.options.visible === false) return;
    this.step();
    const count = this.buildPoints(this.map.getZoom());
    if (!count) return;

    // The map's matrix, moved to our origin (in 64-bit JavaScript numbers, then sent as 32-bit).
    const m = options.defaultProjectionData.mainMatrix;
    const matrix = Float32Array.from(m);
    for (let i = 0; i < 4; i++) matrix[12 + i] = m[12 + i] + ORIGIN[0] * m[i] + ORIGIN[1] * m[4 + i];

    gl.useProgram(this.program);
    gl.uniformMatrix4fv(this.uniforms.u_matrix, false, matrix);
    gl.uniform2f(this.uniforms.u_viewport, gl.drawingBufferWidth / 2, gl.drawingBufferHeight / 2);
    gl.uniform1f(this.uniforms.u_pixel_ratio, gl.drawingBufferWidth / this.map.getCanvas().clientWidth);
    // How far away the middle of the screen is; trains there get their normal size.
    const center = this.map.getCenter();
    const cx = mercatorX(center.lng) - ORIGIN[0];
    const cy = mercatorY(center.lat) - ORIGIN[1];
    gl.uniform1f(this.uniforms.u_center_w, matrix[3] * cx + matrix[7] * cy + matrix[15]);
    const underground = this.options.world === "underground";
    gl.uniform1f(this.uniforms.u_glow, underground ? 0.6 : 0.18);

    gl.bindVertexArray(this.vao);
    gl.bindBuffer(gl.ARRAY_BUFFER, this.buffer);
    gl.bufferData(gl.ARRAY_BUFFER, this.data.subarray(0, count * FLOATS_PER_POINT), gl.DYNAMIC_DRAW);
    gl.disable(gl.DEPTH_TEST);
    gl.enable(gl.BLEND);
    // Underground the light adds up, like LEDs; at street level trains sit on top normally.
    gl.blendFunc(gl.ONE, underground ? gl.ONE : gl.ONE_MINUS_SRC_ALPHA);
    gl.drawArrays(gl.POINTS, 0, count);
    gl.bindVertexArray(null);
  }
}
