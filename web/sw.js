/* global self, caches, URL */
// Service worker: precaches the app shell so the PWA opens instantly and offline. Bump VERSION on every
// release of web/ so installed phones drop the old shell. API calls (/deals, /dev, config.json) always
// go to the network: a cached deal or CoDi charge would show money state that is no longer true.
const VERSION = "v1";
const CACHE = `tratoseguro-shell-${VERSION}`;
const SHELL = [
  "./",
  "index.html",
  "styles.css",
  "tokens.css",
  "app.js",
  "api.js",
  "vendor/qrcode.js",
  "manifest.webmanifest",
  "assets/icono.svg",
  "assets/icono-maskable.svg",
  "assets/icon-192.png",
  "assets/icon-512.png",
  "assets/icon-maskable-512.png",
  "assets/candado.svg",
  "assets/cerradura.svg",
  "assets/confeti.svg",
  "assets/custodia.svg",
  "assets/esperando.svg",
  "assets/grano.svg",
  "assets/liberado.svg",
  "assets/reembolsado.svg",
];

self.addEventListener("install", (e) => {
  e.waitUntil(caches.open(CACHE).then((c) => c.addAll(SHELL)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (e) => {
  e.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
      .then(() => self.clients.claim()),
  );
});

self.addEventListener("fetch", (e) => {
  const url = new URL(e.request.url);
  const live = url.pathname.startsWith("/deals") || url.pathname.startsWith("/dev") || url.pathname.endsWith("/config.json");
  if (e.request.method !== "GET" || url.origin !== self.location.origin || live) return; // network only
  // Network first, so a release reaches the phone on the next open; the cache answers when offline.
  e.respondWith(
    fetch(e.request)
      .then((r) => {
        if (r.ok) caches.open(CACHE).then((c) => c.put(e.request, r.clone()));
        return r;
      })
      .catch(() => caches.match(e.request, { ignoreSearch: true }).then((hit) => hit ?? caches.match("index.html"))),
  );
});
