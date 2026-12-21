// A small, unpushy "Install the app" hint.
//
// Only on phones, only in the browser (not once installed), only from the
// second visit, a few seconds after the map is up. Dismissed once, it never
// comes back. Android browsers offer their own install prompt, which we keep
// for a tap on "Install"; on iPhone the way in is Share -> Add to Home Screen,
// so the hint says that.

const KEY = "nycpulse.installHint"; // "dismissed" or "installed": never show again
const VISITS = "nycpulse.visits";
const DELAY_MS = 8000;

function read(key) {
  try {
    return localStorage.getItem(key);
  } catch {
    return null;
  }
}

function write(key, value) {
  try {
    localStorage.setItem(key, value);
  } catch {
    /* storage blocked: then the hint just won't remember, which is fine */
  }
}

export function isInstalled() {
  return matchMedia("(display-mode: standalone)").matches || navigator.standalone === true;
}

function isPhone() {
  return matchMedia("(pointer: coarse)").matches && Math.min(screen.width, screen.height) < 700;
}

export function isIOS() {
  // iPads report themselves as Macs; a Mac with touch is an iPad.
  return /iPhone|iPad|iPod/.test(navigator.userAgent) || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
}

export function setupInstallHint(hint) {
  if (!hint || isInstalled() || !isPhone() || read(KEY)) return;
  const visits = Number(read(VISITS) || 0) + 1;
  write(VISITS, String(visits));

  const text = hint.querySelector(".install-text");
  const install = hint.querySelector("[data-install]");
  const dismiss = hint.querySelector("[data-dismiss]");
  let prompt = null; // Android's own install prompt, when the browser offers one

  function hide(reason) {
    hint.hidden = true;
    if (reason) write(KEY, reason);
  }

  function show() {
    if (read(KEY) || isInstalled()) return;
    if (prompt) {
      text.textContent = "Put NYC Pulse on your home screen: full screen, one tap away.";
      install.hidden = false;
    } else if (isIOS()) {
      text.textContent = "Put NYC Pulse on your home screen: tap Share, then “Add to Home Screen”.";
      install.hidden = true;
    } else {
      text.textContent = "Put NYC Pulse on your home screen from your browser's menu.";
      install.hidden = true;
    }
    hint.hidden = false;
  }

  addEventListener("beforeinstallprompt", (event) => {
    event.preventDefault(); // we'll offer it in our own quiet way
    prompt = event;
    if (!hint.hidden) show();
  });
  addEventListener("appinstalled", () => hide("installed"));
  dismiss.addEventListener("click", () => hide("dismissed"));
  install.addEventListener("click", async () => {
    if (!prompt) return;
    prompt.prompt();
    const { outcome } = await prompt.userChoice;
    prompt = null;
    hide(outcome === "accepted" ? "installed" : "dismissed");
  });

  if (visits >= 2) setTimeout(show, DELAY_MS);
}

// Installed on an iPhone, the page can end above the bottom of the screen:
// with a see-through status bar, iOS gives the page a viewport that's shorter
// than the screen and fills the strip below with the page background (a
// black or light-blue bar behind the home bar). We measure that strip and
// let the map run on underneath it; the controls stay inside the safe area
// (see --screen-gap in map.css). Only on iOS: Android's screen size includes
// its own system bars, which the page can't draw under anyway.
export function fitInstalledScreen() {
  if (!isInstalled() || !isIOS()) return;
  const root = document.documentElement;
  const update = () => {
    const portrait = innerHeight >= innerWidth;
    const screenHeight = portrait ? Math.max(screen.width, screen.height) : Math.min(screen.width, screen.height);
    const gap = Math.round(screenHeight - innerHeight);
    // A big difference isn't this strip (e.g. the keyboard is open): leave it.
    root.style.setProperty("--screen-gap", `${gap > 0 && gap < 120 ? gap : 0}px`);
  };
  update();
  addEventListener("resize", update);
  addEventListener("orientationchange", () => setTimeout(update, 300));
}

// The service worker: quick starts, an offline page, and updates on next open.
export function registerServiceWorker() {
  if (!("serviceWorker" in navigator)) return;
  navigator.serviceWorker.register("/sw.js", { scope: "/" }).catch(() => {
    /* without it the site works the same, just without the offline page */
  });
}
