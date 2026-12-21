// NYC Pulse's service worker: a small helper the browser keeps for our site.
//
// What it does, per kind of request:
//   /api/... and /health   nothing: straight to the network, never stored.
//                          Live data must never come from a cache.
//   pages (navigation)     always from the network; with no connection, our
//                          friendly /offline page instead.
//   our own files          from this version's cache (stored at install), so
//                          the app starts quickly; anything new is stored on use.
//   other sites (map tiles) nothing: the browser handles them as usual.
//
// The server fills in VERSION (a fingerprint of all our files) and PRECACHE.
// A deploy changes VERSION, so this file changes, the browser installs the new
// worker, and it deletes the old cache: users get the new version on their
// next open.

const VERSION = "__VERSION__";
const CACHE = `nyc-pulse-${VERSION}`;
const PRECACHE = __PRECACHE__;
const OFFLINE_PAGE = "/offline";

// Decide how to handle a request. Kept apart so tests can check it.
function strategyFor(url, method, mode, origin) {
  if (method !== "GET" || url.origin !== origin) return "browser";
  if (url.pathname.startsWith("/api/") || url.pathname === "/health") return "network-only";
  if (mode === "navigate") return "page";
  if (url.pathname.startsWith("/static/") || url.pathname === "/manifest.webmanifest" || url.pathname === "/line-colors.css") {
    return "app-file";
  }
  return "browser";
}

self.addEventListener("install", (event) => {
  event.waitUntil((async () => {
    const cache = await caches.open(CACHE);
    // "no-cache": check with our server, so we never store an old copy.
    await cache.addAll(PRECACHE.map((url) => new Request(url, { cache: "no-cache" })));
    await self.skipWaiting();
  })());
});

self.addEventListener("activate", (event) => {
  event.waitUntil((async () => {
    for (const name of await caches.keys()) {
      if (name.startsWith("nyc-pulse-") && name !== CACHE) await caches.delete(name);
    }
    await self.clients.claim();
  })());
});

async function appFile(request) {
  const cache = await caches.open(CACHE);
  const stored = await cache.match(request);
  if (stored) return stored;
  const response = await fetch(request);
  if (response.ok && response.type === "basic") cache.put(request, response.clone());
  return response;
}

async function page(request) {
  try {
    return await fetch(request);
  } catch {
    const cache = await caches.open(CACHE);
    return (await cache.match(OFFLINE_PAGE)) ?? Response.error();
  }
}

self.addEventListener("fetch", (event) => {
  const { request } = event;
  const strategy = strategyFor(new URL(request.url), request.method, request.mode, self.location.origin);
  // "network-only" and "browser": we don't step in at all, so nothing is stored.
  if (strategy === "page") event.respondWith(page(request));
  else if (strategy === "app-file") event.respondWith(appFile(request));
});
