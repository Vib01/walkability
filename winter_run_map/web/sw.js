// Service worker: makes the map installable and usable offline.
// - The page: network first (so you always get fresh clearing data), cached copy when offline.
// - Leaflet and the app icons: cached on install.
// - Map tiles you've looked at: cached (capped), so the map still draws with no signal.
// - Route planning, the coach and GPX downloads (/api/, /gpx/) always go to the network.
const VERSION = "__VERSION__";  // build_map.py stamps the build time here, so every build updates
const SHELL = "wrm-shell-" + VERSION;
const TILES = "wrm-tiles";      // kept across versions
const MAX_TILES = 1500;         // ~20-30 MB
const PRECACHE = [
  "./", "manifest.webmanifest", "icons/icon-192.png", "icons/icon-512.png",
  "https://unpkg.com/leaflet@1.9.4/dist/leaflet.css",
  "https://unpkg.com/leaflet@1.9.4/dist/leaflet.js",
];

self.addEventListener("install", (e) => {
  e.waitUntil(caches.open(SHELL).then((c) => c.addAll(PRECACHE)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (e) => {
  e.waitUntil(caches.keys()
    .then((keys) => Promise.all(keys.filter((k) => k.startsWith("wrm-shell-") && k !== SHELL).map((k) => caches.delete(k))))
    .then(() => self.clients.claim()));
});

async function networkFirst(req) {
  const cache = await caches.open(SHELL);
  try {
    const res = await fetch(req);
    if (res.ok) cache.put(req.mode === "navigate" ? "./" : req, res.clone());
    return res;
  } catch (err) {
    return (await cache.match(req.mode === "navigate" ? "./" : req)) || (await cache.match("./")) || Response.error();
  }
}

async function tile(req) {
  const cache = await caches.open(TILES);
  const hit = await cache.match(req);
  if (hit) return hit;
  const res = await fetch(req);
  if (res.ok) {
    await cache.put(req, res.clone());
    const keys = await cache.keys();  // simple cap: drop the oldest
    for (let i = 0; i < keys.length - MAX_TILES; i++) await cache.delete(keys[i]);
  }
  return res;
}

async function cacheFirst(req) {
  const cache = await caches.open(SHELL);
  const hit = await cache.match(req);
  if (hit) return hit;
  const res = await fetch(req);
  if (res.ok) cache.put(req, res.clone());
  return res;
}

self.addEventListener("fetch", (e) => {
  const req = e.request;
  if (req.method !== "GET") return;
  const url = new URL(req.url);
  if (url.origin === location.origin && /\/(api|gpx)\//.test(url.pathname)) return;  // always live
  if (req.mode === "navigate" || (url.origin === location.origin && /\/(index\.html)?$/.test(url.pathname))) {
    e.respondWith(networkFirst(req));
  } else if (url.hostname === "server.arcgisonline.com") {
    e.respondWith(tile(req));
  } else if (url.hostname === "unpkg.com" || url.origin === location.origin) {
    e.respondWith(cacheFirst(req));
  }
  // anything else (e.g. OpenStreetMap tiles): straight to the network, not stored
});
