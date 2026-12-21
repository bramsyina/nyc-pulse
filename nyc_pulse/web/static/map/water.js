// Glossy water at street level, made from OpenFreeMap's water shapes.
//
//   deep color     the water itself (st-water)
//   shallows       a wide, blurred, light band just inside every shoreline, so
//                  the water goes from deep in the middle to light at the edge
//   shimmer        a small ripple pattern laid over the water. We draw it
//                  ourselves in the browser (64 x 64 pixels, waves that repeat
//                  seamlessly) and redraw it a few times a second, so the
//                  highlights slide gently. GFX Low and "reduce motion": still.
//   shore          the thin white line that was already there (st-shore)
//
// Three looks (?look=aqua|glass|lagoon): glossy aqua (default), deep blue
// glass, bright lagoon.

export const WATER_LOOKS = {
  aqua: { deep: "#13b1d8", shallow: "#8ef0f5", shimmer: [255, 255, 255], strength: 0.55 },
  glass: { deep: "#1667cc", shallow: "#63bdf2", shimmer: [220, 240, 255], strength: 0.45 },
  lagoon: { deep: "#14cdbf", shallow: "#b4fbe8", shimmer: [255, 255, 240], strength: 0.6 },
};
const SIZE = 64;
const FRAME_MS = 140; // about 7 updates a second: enough for slow water

// One frame of the ripple pattern: soft white highlights where a few
// crossing waves add up. Every wave repeats a whole number of times across the
// image, so the tiles meet without a seam. Returns RGBA bytes.
export function rippleFrame(t, rgb = [255, 255, 255], strength = 0.55) {
  const data = new Uint8ClampedArray(SIZE * SIZE * 4);
  const k = (2 * Math.PI) / SIZE;
  for (let y = 0; y < SIZE; y++) {
    for (let x = 0; x < SIZE; x++) {
      // Long, gently bending crests: one wave mostly across, bent by two slower ones.
      const bend = 0.9 * Math.sin(k * (x + y) + t * 0.4) + 0.5 * Math.sin(k * (2 * x - y) - t * 0.3);
      const v = Math.sin(k * 3 * y + bend * 1.6 + t * 0.8);
      const glint = Math.max(0, (v - 0.82) / 0.18); // only the very tops of the crests
      const i = (y * SIZE + x) * 4;
      data[i] = rgb[0];
      data[i + 1] = rgb[1];
      data[i + 2] = rgb[2];
      data[i + 3] = Math.round(255 * strength * glint * glint * (0.55 + 0.45 * Math.sin(k * (x - 2 * y) + t * 0.5)));
    }
  }
  return data;
}

export class Water {
  constructor(map, { before }) {
    this.map = map;
    this.settings = { world: "underground", look: "aqua", graphics: "high", still: false };
    this.lastFrame = 0;
    this.started = performance.now();
    const look = WATER_LOOKS.aqua;
    map.addImage("water-ripple", { width: SIZE, height: SIZE, data: rippleFrame(0, look.shimmer, look.strength) });
    const hidden = { visibility: "none" };
    const source = { source: "openmaptiles", "source-layer": "water", filter: ["!=", ["get", "brunnel"], "tunnel"] };
    map.addLayer({
      id: "st-water-shallows", type: "line", ...source, layout: { ...hidden, "line-join": "round" },
      paint: {
        "line-color": look.shallow,
        // Water outlines run with the water on their right, so a positive offset is inside.
        "line-width": ["interpolate", ["exponential", 1.6], ["zoom"], 10, 3, 14, 18, 17, 70],
        "line-offset": ["interpolate", ["exponential", 1.6], ["zoom"], 10, 1.5, 14, 9, 17, 35],
        "line-blur": ["interpolate", ["exponential", 1.6], ["zoom"], 10, 3, 14, 16, 17, 60],
        "line-opacity": 0.75,
      },
    }, before);
    map.addLayer({
      id: "st-water-shimmer", type: "fill", ...source, layout: hidden,
      paint: { "fill-pattern": "water-ripple", "fill-opacity": ["interpolate", ["linear"], ["zoom"], 10, 0.25, 14, 0.6] },
    }, before);
  }

  configure({ world, look, graphics, still }) {
    Object.assign(this.settings, Object.fromEntries(Object.entries({ world, look, graphics, still })
      .filter(([, v]) => v !== undefined && v !== null)));
    const street = this.settings.world === "street";
    const colors = WATER_LOOKS[this.settings.look] ?? WATER_LOOKS.aqua;
    for (const id of ["st-water-shallows", "st-water-shimmer"]) {
      this.map.setLayoutProperty(id, "visibility", street ? "visible" : "none");
    }
    this.map.setPaintProperty("st-water", "fill-color", colors.deep);
    this.map.setPaintProperty("st-water-shallows", "line-color", colors.shallow);
    this.drawRipples(performance.now(), true);
  }

  /** True while the ripples move (the map then keeps repainting). */
  get animating() {
    return this.settings.world === "street" && this.settings.graphics !== "low" && !this.settings.still;
  }

  /** Called every animation frame; redraws the ripples a few times a second. */
  tick(now) {
    if (this.animating) this.drawRipples(now, false);
  }

  drawRipples(now, force) {
    if (!force && now - this.lastFrame < FRAME_MS) return;
    this.lastFrame = now;
    const colors = WATER_LOOKS[this.settings.look] ?? WATER_LOOKS.aqua;
    const t = this.animating ? (now - this.started) / 1000 : 0;
    this.map.updateImage("water-ripple", { width: SIZE, height: SIZE, data: rippleFrame(t, colors.shimmer, colors.strength) });
  }
}
