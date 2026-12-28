const CACHE_VERSION = "g2j-electro-v1";
const IMG_CACHE = "g2j-electro-images-v1";

const APP_SHELL = [
  "./",
  "./index.html",
  "./manifest.json",
  "./assets/app.css",
  "./assets/app.js",
  "./assets/icon.svg",
  "./assets/symbols_legend.jpg",
  "./data/pdf_app_data.js"
];

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches.open(CACHE_VERSION)
      .then((cache) => cache.addAll(APP_SHELL))
      .then(() => self.skipWaiting())
      .catch(() => self.skipWaiting())
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(
        keys
          .filter((k) => k !== CACHE_VERSION && k !== IMG_CACHE)
          .map((k) => caches.delete(k))
      )
    ).then(() => self.clients.claim())
  );
});

self.addEventListener("fetch", (event) => {
  const req = event.request;
  if (req.method !== "GET") return;

  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;

  // Never cache dev editor or API endpoints
  if (
    url.pathname.includes("/api/") ||
    url.pathname.endsWith("/dev.html") ||
    url.pathname.endsWith("/dev_editor.js")
  ) {
    return;
  }

  // Schematic images: Cache-first (fast offline loading in garage)
  if (url.pathname.includes("/assets/pdf_upright/")) {
    event.respondWith(
      caches.open(IMG_CACHE).then(async (cache) => {
        const cached = await cache.match(req);
        if (cached) return cached;
        const resp = await fetch(req);
        if (resp && resp.ok) {
          cache.put(req, resp.clone());
        }
        return resp;
      })
    );
    return;
  }

  // App shell & data bundle: Network-first with cache fallback
  event.respondWith(
    fetch(req)
      .then((resp) => {
        if (resp && resp.ok) {
          const copy = resp.clone();
          caches.open(CACHE_VERSION).then((cache) => cache.put(req, copy));
        }
        return resp;
      })
      .catch(() => caches.match(req))
  );
});
