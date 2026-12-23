// The layers menu: which parts of the map you want to see, remembered on this
// device. Lines and stations always show; they are the map.
//
// We store what's switched OFF ("bikes,trees"), not what's on: a layer we add
// later (events) then simply starts on, also for people who used the menu before.

export const LAYERS_KEY = "nycpulse.layers-off";
export const LAYERS = ["trains", "bikes", "buses", "weather", "events", "buildings", "trees"]; // the checkboxes in map.html

/** The stored text -> {trains: true, bikes: false, ...}. Anything unknown is ignored. */
export function readLayers(text) {
  const off = new Set(String(text ?? "").split(","));
  return Object.fromEntries(LAYERS.map((id) => [id, !off.has(id)]));
}

/** {trains: true, bikes: false, ...} -> the text to store. */
export function writeLayers(shown) {
  return LAYERS.filter((id) => !shown[id]).join(",");
}
