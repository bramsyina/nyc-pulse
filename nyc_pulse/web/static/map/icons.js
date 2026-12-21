// Our own little weather icons, drawn as SVG shapes (colors come from map.css
// classes, so the same icon fits the LED world and the glossy street world).

const SVG = "http://www.w3.org/2000/svg";

function shape(tag, attributes) {
  const node = document.createElementNS(SVG, tag);
  for (const [key, value] of Object.entries(attributes)) node.setAttribute(key, value);
  return node;
}

const CLOUD = "M7 19h10.5a4 4 0 0 0 .4-8 5.5 5.5 0 0 0-10.6 1.4A3.3 3.3 0 0 0 7 19z";

function sun(cx, cy, r, rays = true) {
  const group = shape("g", { class: "wx-sun" });
  group.append(shape("circle", { cx, cy, r }));
  if (rays) {
    for (let i = 0; i < 8; i++) {
      const a = (i * Math.PI) / 4;
      const inner = r + 1.6;
      const outer = r + 3.4;
      group.append(shape("line", {
        x1: cx + Math.cos(a) * inner, y1: cy + Math.sin(a) * inner,
        x2: cx + Math.cos(a) * outer, y2: cy + Math.sin(a) * outer,
      }));
    }
  }
  return group;
}

function moon(cx, cy, r) {
  // A crescent: a circle with a bite taken out of it.
  const d = `M${cx + r * 0.2} ${cy - r} a${r} ${r} 0 1 0 ${r * 0.8} ${r * 1.55} a${r * 0.8} ${r * 0.8} 0 0 1 -${r * 0.8} -${r * 1.55}z`;
  return shape("path", { class: "wx-moon", d });
}

function drops(kind) {
  const group = shape("g", { class: kind === "snow" ? "wx-snow" : "wx-rain" });
  for (const [x, y] of [[8.5, 21], [12.5, 22.5], [16.5, 21]]) {
    group.append(kind === "snow"
      ? shape("circle", { cx: x, cy: y + 0.5, r: 1.2 })
      : shape("line", { x1: x, y1: y - 0.6, x2: x - 1, y2: y + 1.8 }));
  }
  return group;
}

// condition: clear, partly, cloudy, rain, snow, storm, fog, wind (see fetcher/weather.py)
export function weatherIcon(condition, day = true) {
  const svg = shape("svg", { viewBox: "0 0 24 26", class: `wx wx-${condition}`, "aria-hidden": "true", focusable: "false" });
  const cloud = (cls = "wx-cloud") => shape("path", { class: cls, d: CLOUD });
  switch (condition) {
    case "clear":
      svg.append(day ? sun(12, 12, 4.6) : moon(11, 12, 6));
      break;
    case "partly":
      svg.append(day ? sun(9, 9, 3.6) : moon(8, 8.5, 4.5), cloud());
      break;
    case "rain":
    case "snow":
      svg.append(cloud(), drops(condition));
      break;
    case "storm": {
      svg.append(cloud("wx-cloud wx-dark"), shape("path", { class: "wx-bolt", d: "M12.5 17.5 10 22h2.6l-1.3 3.6 4-5.2h-2.6l1.4-2.9z" }));
      break;
    }
    case "fog": {
      const group = shape("g", { class: "wx-fog" });
      for (const y of [9, 13, 17, 21]) group.append(shape("line", { x1: 4 + (y % 3), y1: y, x2: 20 - (y % 3), y2: y }));
      svg.append(group);
      break;
    }
    case "wind": {
      const group = shape("g", { class: "wx-wind" });
      group.append(
        shape("path", { d: "M3 10h12a3 3 0 1 0-3-3" }),
        shape("path", { d: "M3 15h16a3 3 0 1 1-3 3" }),
        shape("path", { d: "M3 20h8" }),
      );
      svg.append(group);
      break;
    }
    default:
      svg.append(cloud());
  }
  return svg;
}

// Words for each condition, for chips and screen readers.
export const CONDITION_WORDS = {
  clear: ["Sunny", "Clear"],
  partly: ["Partly sunny", "Partly cloudy"],
  cloudy: ["Cloudy", "Cloudy"],
  rain: ["Rain", "Rain"],
  snow: ["Snow", "Snow"],
  storm: ["Thunderstorms", "Thunderstorms"],
  fog: ["Fog", "Fog"],
  wind: ["Windy", "Windy"],
};

export function conditionWord(condition, day = true) {
  const words = CONDITION_WORDS[condition] ?? CONDITION_WORDS.cloudy;
  return day ? words[0] : words[1];
}
