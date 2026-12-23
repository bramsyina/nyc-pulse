// Hover and touch readout for the line charts ("today vs normal", and a corridor's months).
// A vertical line snaps to the nearest point and a small box shows its values. The page works without this script; it only adds the readout.
(function () {
  const chart = document.getElementById("gap-chart");
  if (!chart) return;

  const points = JSON.parse(chart.querySelector(".chart-data").textContent);
  const plot = chart.querySelector(".plot");
  const crosshair = chart.querySelector(".crosshair");
  const tooltip = chart.querySelector(".tooltip");

  function nearestPoint(percent) {
    let best = points[0];
    for (const point of points) {
      if (Math.abs(point.x - percent) < Math.abs(best.x - percent)) best = point;
    }
    return best;
  }

  // A point brings its own rows, or it's a gap chart point with "today" and "normal" in minutes.
  function rowsOf(point) {
    const minutes = (value) => (value === null ? "--" : value + " min");
    return point.rows || [[minutes(point.today), "today", "key-today"], [minutes(point.normal), "normal", "key-normal"]];
  }

  function row(value, label, keyClass) {
    // Built with textContent, never innerHTML, so data can't inject markup.
    const line = document.createElement("div");
    const key = document.createElement("i");
    key.className = keyClass ? "key " + keyClass : "";
    const strong = document.createElement("strong");
    strong.textContent = value;
    line.append(key, strong, " " + label);
    return line;
  }

  function show(event) {
    const box = plot.getBoundingClientRect();
    const percent = ((event.clientX - box.left) / box.width) * 100;
    const point = nearestPoint(percent);
    crosshair.style.left = point.x + "%";
    crosshair.hidden = false;

    const time = document.createElement("div");
    time.className = "tooltip-time";
    time.textContent = point.time;
    tooltip.replaceChildren(time, ...rowsOf(point).map(([value, label, key]) => row(value, label, key)));
    // Keep the box inside the chart: flip it to the left on the right half.
    tooltip.style.left = point.x < 55 ? `calc(${point.x}% + 10px)` : "";
    tooltip.style.right = point.x >= 55 ? `calc(${100 - point.x}% + 10px)` : "";
    tooltip.hidden = false;
  }

  function hide() {
    crosshair.hidden = true;
    tooltip.hidden = true;
  }

  plot.addEventListener("pointermove", show);
  plot.addEventListener("pointerdown", show);
  plot.addEventListener("pointerleave", hide);
})();
