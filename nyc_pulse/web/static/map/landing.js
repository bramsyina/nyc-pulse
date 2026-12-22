// Where rising to street level lands. Plain logic, tested in tests/test_landing.py.
//
// Rising goes straight up: you land above the place you were looking at. But a
// visitor who hasn't moved the map yet didn't pick a place. On a wide screen the
// underground map is centered on Williamsburg (so all the lines fit), so there
// they land at street level's own starting view instead: Manhattan.

const SAME_PLACE_DEGREES = 0.002; // about 200 meters: rounding, not a drag
const SAME_ZOOM = 1; // zoomed in further than this is picking a place too

/** view and the two homes are { center: [lng, lat], zoom }. Returns [lng, lat]. */
export function landingCenter(view, undergroundHome, streetHome) {
  const untouched = Math.abs(view.center[0] - undergroundHome.center[0]) < SAME_PLACE_DEGREES
    && Math.abs(view.center[1] - undergroundHome.center[1]) < SAME_PLACE_DEGREES
    && Math.abs(view.zoom - undergroundHome.zoom) < SAME_ZOOM;
  return untouched ? streetHome.center : view.center;
}
