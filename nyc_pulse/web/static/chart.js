// Hover and touch readout for the "today vs normal" chart.
// A vertical line snaps to the nearest 15-minute bucket and a small box shows
// both values. The page works without this script; it only adds the readout.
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

  function row(value, label, keyClass) {
    // Built with textContent, never innerHTML, so data can't inject markup.
    const line = document.createElement("div");
    const key = document.createElement("i");
    key.className = "key " + keyClass;
    const strong = document.createElement("strong");
    strong.textContent = value === null ? "--" : value + " min";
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
    tooltip.replaceChildren(time, row(point.today, "today", "key-today"), row(point.normal, "normal", "key-normal"));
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
