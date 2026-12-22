// Our own event markers, drawn once on a canvas: no image files, no data: URLs.
//
// Three styles (?look=balloons|tickets|beams). Each category has a color and a
// simple white shape we drew ourselves.

export const CATEGORY_COLORS = {
  holiday: "#f4475f", culture: "#e254b4", nature: "#2fae54", market: "#f58a1f", active: "#2b8df0", community: "#12a5b0",
};
const GROUP = "#0f5f86"; // several events in one spot
const SCALE = 3; // drawn sharp enough for phone screens

function canvas(width, height) {
  const node = document.createElement("canvas");
  node.width = width * SCALE;
  node.height = height * SCALE;
  const ctx = node.getContext("2d", { willReadFrequently: true });
  ctx.scale(SCALE, SCALE);
  ctx.lineJoin = ctx.lineCap = "round";
  return ctx;
}

function mix(color, other, amount) {
  const part = (hex, i) => parseInt(hex.slice(1 + i * 2, 3 + i * 2), 16);
  return `rgb(${[0, 1, 2].map((i) => Math.round(part(color, i) * (1 - amount) + part(other, i) * amount)).join(",")})`;
}

// The white shape inside a marker, about 2r wide around (x, y).
export function drawShape(ctx, category, x, y, r) {
  ctx.save();
  ctx.translate(x, y);
  ctx.scale(r / 10, r / 10);
  ctx.fillStyle = ctx.strokeStyle = "#ffffff";
  ctx.lineWidth = 2.4;
  ctx.beginPath();
  if (category === "holiday") { // a star
    for (let i = 0; i < 10; i++) {
      const angle = (i * Math.PI) / 5 - Math.PI / 2, length = i % 2 ? 4.2 : 9.6;
      ctx.lineTo(Math.cos(angle) * length, Math.sin(angle) * length);
    }
    ctx.closePath();
    ctx.fill();
  } else if (category === "culture") { // a music note
    ctx.ellipse(-3.4, 6, 3.9, 3, -0.4, 0, Math.PI * 2);
    ctx.fill();
    ctx.beginPath();
    ctx.moveTo(0.2, 5.4); ctx.lineTo(0.2, -8.4); ctx.quadraticCurveTo(2.4, -4.6, 7, -3.4);
    ctx.stroke();
  } else if (category === "nature") { // a leaf
    ctx.moveTo(-7.5, 7.5); ctx.bezierCurveTo(-9.5, -5, 0, -9, 8.5, -8.5); ctx.bezierCurveTo(9, 1.5, 4, 9.5, -7.5, 7.5);
    ctx.fill();
    ctx.globalCompositeOperation = "destination-out";
    ctx.lineWidth = 1.3;
    ctx.beginPath(); ctx.moveTo(-6, 6); ctx.lineTo(4.5, -4.5); ctx.stroke();
  } else if (category === "market") { // a basket
    ctx.moveTo(-8.6, -1.6); ctx.lineTo(8.6, -1.6); ctx.lineTo(6.2, 8); ctx.lineTo(-6.2, 8); ctx.closePath();
    ctx.fill();
    ctx.beginPath(); ctx.arc(0, -1.6, 5.8, Math.PI, 0); ctx.stroke();
  } else if (category === "active") { // a bolt
    for (const [px, py] of [[2.6, -9.5], [-6.6, 1.6], [-0.8, 1.6], [-2.6, 9.5], [6.6, -2], [0.8, -2]]) ctx.lineTo(px, py);
    ctx.closePath();
    ctx.fill();
  } else { // community: two people
    for (const side of [-1, 1]) {
      ctx.beginPath(); ctx.arc(side * 4.3, -4, 3, 0, Math.PI * 2); ctx.fill();
      ctx.beginPath(); ctx.arc(side * 4.3, 7, 4.2, Math.PI, 0); ctx.fill();
    }
  }
  ctx.restore();
}

function shadow(ctx, on) {
  ctx.shadowColor = on ? "rgba(10, 50, 80, 0.4)" : "transparent";
  ctx.shadowBlur = on ? 4 * SCALE : 0;
  ctx.shadowOffsetY = on ? 2 * SCALE : 0;
}

function glossy(ctx, color, top, bottom) {
  const fill = ctx.createLinearGradient(0, top, 0, bottom);
  fill.addColorStop(0, mix(color, "#ffffff", 0.5));
  fill.addColorStop(0.42, mix(color, "#ffffff", 0.08));
  fill.addColorStop(0.5, color);
  fill.addColorStop(1, mix(color, "#ffffff", 0.28));
  return fill;
}

function shine(ctx, x, y, width, height) {
  ctx.beginPath();
  ctx.ellipse(x, y, width, height, -0.35, 0, Math.PI * 2);
  ctx.fillStyle = "rgba(255, 255, 255, 0.72)";
  ctx.fill();
}

const DRAW = {
  // A glossy balloon on a string: it floats above the roofs and points at the spot.
  balloons(color, category) {
    const ctx = canvas(48, 74);
    ctx.strokeStyle = "rgba(20, 70, 95, 0.75)";
    ctx.lineWidth = 1.3;
    ctx.beginPath(); ctx.moveTo(24, 48); ctx.bezierCurveTo(20, 56, 28, 63, 24, 73); ctx.stroke();
    shadow(ctx, true);
    ctx.beginPath();
    ctx.moveTo(24, 47); ctx.bezierCurveTo(8, 40, 5, 28, 5, 23); ctx.arc(24, 23, 19, Math.PI, 0); ctx.bezierCurveTo(43, 28, 40, 40, 24, 47);
    ctx.fillStyle = glossy(ctx, color, 4, 47);
    ctx.fill();
    shadow(ctx, false);
    ctx.strokeStyle = "#ffffff"; ctx.lineWidth = 1.8; ctx.stroke();
    ctx.beginPath(); ctx.moveTo(24, 46); ctx.lineTo(20.5, 51); ctx.lineTo(27.5, 51); ctx.closePath(); ctx.fillStyle = color; ctx.fill();
    shine(ctx, 16.5, 12, 6.5, 3.4);
    if (category) drawShape(ctx, category, 24, 25.5, 10);
    return ctx;
  },
  // A ticket stub with a point under it.
  tickets(color, category) {
    const ctx = canvas(60, 48);
    shadow(ctx, true);
    ctx.beginPath();
    ctx.moveTo(8, 4); ctx.lineTo(52, 4); ctx.quadraticCurveTo(56, 4, 56, 8); ctx.lineTo(56, 15); ctx.arc(56, 20, 5, -Math.PI / 2, Math.PI / 2, true);
    ctx.lineTo(56, 32); ctx.quadraticCurveTo(56, 36, 52, 36); ctx.lineTo(35, 36); ctx.lineTo(30, 45); ctx.lineTo(25, 36); ctx.lineTo(8, 36);
    ctx.quadraticCurveTo(4, 36, 4, 32); ctx.lineTo(4, 25); ctx.arc(4, 20, 5, Math.PI / 2, -Math.PI / 2, true); ctx.lineTo(4, 8); ctx.quadraticCurveTo(4, 4, 8, 4);
    ctx.fillStyle = glossy(ctx, color, 4, 36);
    ctx.fill();
    shadow(ctx, false);
    ctx.strokeStyle = "#ffffff"; ctx.lineWidth = 1.8; ctx.stroke();
    ctx.setLineDash([2.5, 3]); ctx.lineWidth = 1.2;
    ctx.beginPath(); ctx.moveTo(44, 8); ctx.lineTo(44, 33); ctx.stroke();
    ctx.setLineDash([]);
    if (category) drawShape(ctx, category, 26, 20.5, 10);
    return ctx;
  },
  // A beam of light standing on the spot, with a glowing button at its foot.
  beams(color, category) {
    const ctx = canvas(44, 150);
    const light = ctx.createLinearGradient(0, 128, 0, 0);
    light.addColorStop(0, mix(color, "#ffffff", 0.35)); light.addColorStop(1, "rgba(255, 255, 255, 0)");
    ctx.globalAlpha = 0.85;
    ctx.fillStyle = light;
    ctx.beginPath(); ctx.moveTo(13, 128); ctx.lineTo(16, 0); ctx.lineTo(28, 0); ctx.lineTo(31, 128); ctx.fill();
    ctx.globalAlpha = 1;
    shadow(ctx, true);
    ctx.beginPath(); ctx.arc(22, 128, 17, 0, Math.PI * 2); ctx.fillStyle = glossy(ctx, color, 111, 145); ctx.fill();
    shadow(ctx, false);
    ctx.strokeStyle = "#ffffff"; ctx.lineWidth = 1.8; ctx.stroke();
    if (category) drawShape(ctx, category, 22, 128, 9.5);
    return ctx;
  },
};
export const EVENT_STYLES = Object.keys(DRAW);

// Where the number of a grouped marker goes: pixels up from the spot, at size 1.
export const COUNT_LIFT = { balloons: 49, tickets: 28, beams: 22 };

/** Add the images of one style to the map (once): "ev-balloons-holiday", ..., "ev-balloons-group". */
export function addMarkerImages(map, style) {
  for (const [category, color] of [...Object.entries(CATEGORY_COLORS), ["group", GROUP]]) {
    const id = `ev-${style}-${category}`;
    if (map.hasImage(id)) continue;
    const ctx = DRAW[style](color, category === "group" ? null : category);
    map.addImage(id, ctx.getImageData(0, 0, ctx.canvas.width, ctx.canvas.height), { pixelRatio: SCALE });
  }
}

/** The LED sign's plate underground: it stretches around its text. */
export function addSignImages(map) {
  for (const [id, line, fill] of [["ev-sign", "#7a5418", "#0a0805"], ["ev-sign-tonight", "#ffb22e", "#1d1204"]]) {
    if (map.hasImage(id)) continue;
    const ctx = canvas(20, 16);
    ctx.beginPath(); ctx.roundRect(1, 1, 18, 14, 3); ctx.fillStyle = fill; ctx.fill();
    ctx.strokeStyle = line; ctx.lineWidth = 1.4; ctx.stroke();
    const s = SCALE;
    map.addImage(id, ctx.getImageData(0, 0, 20 * s, 16 * s), { pixelRatio: s, stretchX: [[6 * s, 14 * s]], stretchY: [[6 * s, 10 * s]], content: [4 * s, 3 * s, 16 * s, 13 * s] });
  }
}
